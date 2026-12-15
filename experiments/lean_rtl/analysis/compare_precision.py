"""Pair two complete five-sample runs. Use only native outcomes, never replay scores."""
import argparse
import csv
import json
import tempfile
from collections import Counter
from pathlib import Path

SUITES = {'vev2': 'VerilogEval V2', 'rtllm': 'RTLLM V2', 'chipbench': 'ChipBench-SC',
          'cvdp': 'CVDP cid003', 'all': '合计'}
FIELDS = ('functional', 'strict', 'emitted_rtl', 'tokens')


def read_run(root):
    manifest = json.loads((root/'manifest.json').read_text())
    prompts = {(s, t): h for s, tasks in manifest['prompts'].items() for t, h in tasks.items()}
    seeds = manifest['seeds']
    if len(set(seeds)) != 5 or len(seeds) != 5 or set(s for s, t in prompts) != set(SUITES) - {'all'}:
        raise ValueError(f'{root} 需要四套题和五个不同种子')
    expected = {(s, t, n) for s, t in prompts for n in seeds}
    records = {}
    with (root/'samples.csv').open(newline='', encoding='utf-8-sig') as stream:
        for r in csv.DictReader(stream):
            key = (r['suite'], r['task'], int(r['sample']))
            if key in records or key not in expected:
                raise ValueError(f'{root} 样本重复或不在名单中 {key}')
            records[key] = (r['functional'], r['strict'], int(r['emitted_rtl']), int(r['tokens']))
    if expected != records.keys():
        raise ValueError(f'{root} 缺少 {len(expected - records.keys())} 个样本')
    # Reject stale exports, including post-hoc substitutions for timeouts or testbench failures.
    rows = json.loads((root/'results.json').read_text())
    native = {(r['suite'], r['id'], r['sample']):
              (r['status'], r.get('strict', r['status']), int(r.get('rtl', False)), r['tokens'])
              for r in rows}
    if len(rows) != len(records) or records != native:
        raise ValueError(f'{root} 的 samples.csv 与原生 results.json 不一致')
    return manifest, prompts, records


def write_csv(path, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def paired_counts(left, right):
    return dict(both=len(left & right), gained=len(right - left), lost=len(left - right))


def summarize(suite, mode, paired):
    keys = [k for k in paired if k[0] == suite or suite == 'all']
    tasks = len({k[:2] for k in keys})
    row = dict(suite=suite, mode=mode, tasks=tasks, samples=len(keys))
    solved = []
    for side in ('base', 'new'):
        outcome = Counter(paired[k][side+'_'+mode] for k in keys)
        solved.append({k[:2] for k in keys if paired[k][side+'_'+mode] == 'pass'})
        metrics = dict(rtl=sum(paired[k][side+'_emitted_rtl'] for k in keys),
                       passed=outcome['pass'], solved=len(solved[-1]),
                       pass_at_1=outcome['pass']/len(keys), pass_at_5=len(solved[-1])/tasks,
                       timeout=outcome['timeout'], generation_limit=outcome['generation_limit'],
                       tb_incompat=outcome['tb_incompat'], evaluation_error=outcome['evaluation_error'])
        row.update({side+'_'+k: v for k, v in metrics.items()})
    row.update(paired_counts(*solved), neither=tasks-len(solved[0] | solved[1]))
    for k in ('pass_at_1', 'pass_at_5'):
        row['delta_'+k+'_pp'] = round(100*(row['new_'+k] - row['base_'+k]), 6)
    return row


def compare(base, new, output, labels):
    left, lp, a = read_run(base)
    right, rp, b = read_run(new)
    if a.keys() != b.keys():
        raise ValueError('两边题目或种子不匹配，不能进行配对统计')
    paired, questions = {}, []
    for s, t in lp:
        info = dict(suite=s, task=t, prompt_equal=int(lp[s,t] == rp[s,t]))
        samples = []
        for seed in sorted(left['seeds']):
            key = s, t, seed
            row = dict(**info, sample=seed)
            for side, data in [('base', a), ('new', b)]:
                row.update({side+'_'+name: value for name, value in zip(FIELDS, data[key])})
            paired[key] = row
            samples.append(row)
        for side in ('base', 'new'):
            for mode in ('functional', 'strict'):
                statuses = [r[side+'_'+mode] for r in samples]
                info[side+'_'+mode+'_passes'] = statuses.count('pass')
                info[side+'_'+mode+'_outcomes'] = ' '.join(statuses)
            info[side+'_rtl'] = sum(r[side+'_emitted_rtl'] for r in samples)
        for mode in ('functional', 'strict'):
            solved = tuple(info[k+'_'+mode+'_passes'] > 0 for k in ('base', 'new'))
            info[mode+'_pair'] = {(False, True): 'gained', (True, False): 'lost',
                                  (True, True): 'both', (False, False): 'neither'}[solved]
        questions.append(info)

    summary = [summarize(s, mode, paired) for mode in ('functional', 'strict') for s in SUITES
               if mode == 'functional' or s in ('chipbench', 'all')]
    output.mkdir(exist_ok=True, parents=True)
    write_csv(output/'comparison.csv', summary)
    write_csv(output/'paired_tasks.csv', questions)
    write_csv(output/'paired_samples.csv', list(paired.values()))
    old, cur = labels
    same = sum(r['prompt_equal'] for r in questions)
    lines = [f'# {old} 与 {cur} 的逐题对比', '',
             f'按题库、题号和种子配对了 {len(lp)} 题、{len(a):,} 个样本对。各表均按 {old} → {cur} 的顺序展示。',
             '仅使用两次运行的原生结果。pass@1 为通过样本占比，pass@5 为五份样本中至少一份通过的题目占比。'
             '合计按题数加权，超时、测试台异常和未生成 RTL 均计入分母。', '',
             '## 功能仿真与严格评分', '',
             '|题库与口径|通过样本|pass@1|变化（百分点）|通过题数|pass@5|变化（百分点）|',
             '|---|---:|---:|---:|---:|---:|---:|']

    def pair(key, fmt=''):
        return ' → '.join(format(r[side+'_'+key], fmt) for side in ('base', 'new'))

    for r in summary:
        label = SUITES[r['suite']] + (' 严格' if r['mode']=='strict' else '')
        lines.append(f"|{label}|{pair('passed')} / {r['samples']}|{pair('pass_at_1','.2%')}|"
                     f"{r['delta_pass_at_1_pp']:+.2f}|{pair('solved')} / {r['tasks']}|"
                     f"{pair('pass_at_5','.2%')}|{r['delta_pass_at_5_pp']:+.2f}|")
    lines += ['', '## 得失题数与样本去向', '',
              '新增和失去均按 pass@5 判定。生成 RTL 表示已导出并完成接线。超时和达到生成上限分列。', '',
              '|题库与口径|均通过|新增|失去|均未通过|生成 RTL|超时|达到生成上限|测试台异常|',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for r in summary:
        label = SUITES[r['suite']] + (' 严格' if r['mode']=='strict' else '')
        lines.append(f"|{label}|{r['both']}|{r['gained']}|{r['lost']}|{r['neither']}|"
                     f"{pair('rtl')}|{pair('timeout')}|{pair('generation_limit')}|{pair('tb_incompat')}|")
    lines += ['', '## 可比性', '', f'两次清单中 {same}/{len(lp)} 道题的提示词 SHA-256 一致。', '',
              f'|配置|{old}|{cur}|', '|---|---|---|']
    changed = []
    for key in sorted((left.keys() | right.keys()) - {'scripts', 'prompts'}):
        values = [json.dumps(m.get(key), sort_keys=True, ensure_ascii=False) for m in (left, right)]
        lines.append(f'|{key}|`{values[0]}`|`{values[1]}`|')
        if values[0] != values[1]:
            changed.append(key)
    scripts = sorted(k for k in left['scripts'].keys() | right['scripts'].keys()
                     if left['scripts'].get(k) != right['scripts'].get(k))
    lines += ['', '配置差异为 ' + ('、'.join(changed) or '无') + '。脚本哈希差异为 ' +
              ('、'.join(scripts) or '无') + '。']
    if 'model' in changed and same == len(lp) and set(changed) <= {'checkpoint','model','replay'}:
        lines += ['此表比较不同模型。题目、用户提示和采样参数相同。每个模型使用自己的分词器和对话模板，五次独立采样的结果也会受到随机波动影响。']
    elif scripts or set(changed)-{'checkpoint','replay'} or same != len(lp):
        lines += ['两次运行存在配置、提示词或脚本差异，分数变化不能单独归因于数值精度。']
    elif changed:
        lines += ['checkpoint 记录权重及精度，replay 标记复用的历史回答。两边采用相同提示、种子和评分器。每题仅五次采样，单次差值可能受随机波动影响。']
    lines += ['', '[汇总 CSV](comparison.csv) · [逐题得失](paired_tasks.csv) · [逐样本状态](paired_samples.csv)',
              '', f'基线目录为 `{base}`，对照目录为 `{new}`。']
    (output/'COMPARISON.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('new', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--labels', nargs=2, default=('FP8', 'BF16'))
    args = parser.parse_args()
    if args.base.samefile(args.new):
        with tempfile.TemporaryDirectory() as out:
            rows = compare(args.base, args.new, Path(out), args.labels)
            if any(r['gained'] or r['lost'] or r['delta_pass_at_1_pp'] for r in rows):
                raise ValueError('同一份输入自测失败')
            print('同目录自测通过，没有保存报告。')
    else:
        out = args.out or args.new
        compare(args.base, args.new, out, args.labels)
        print(out/'COMPARISON.md')
