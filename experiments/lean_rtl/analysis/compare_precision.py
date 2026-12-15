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
    if sorted(seeds) != list(range(5)) or set(s for s, t in prompts) != set(SUITES) - {'all'}:
        raise ValueError(f'{root} 需要四套题及编号 0–4 的五个种子')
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
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def paired_counts(left, right):
    return dict(both=len(left & right), gained=len(right - left), lost=len(left - right))


def summarize(suite, mode, paired):
    keys = [k for k in paired if k[0] == suite or suite == 'all']
    task_ids = {k[:2] for k in keys}
    tasks = len(task_ids)
    row = dict(suite=suite, mode=mode, tasks=tasks, samples=len(keys))
    first, solved = [], []
    for side in ('base', 'new'):
        outcome = Counter(paired[k][side+'_'+mode] for k in keys)
        # Sample IDs define the first attempt, regardless of file or completion order.
        first.append({task for task in task_ids if paired[(*task, 0)][side+'_'+mode] == 'pass'})
        solved.append({k[:2] for k in keys if paired[k][side+'_'+mode] == 'pass'})
        metrics = dict(rtl=sum(paired[k][side+'_emitted_rtl'] for k in keys),
                       passed=outcome['pass'], first_passed=len(first[-1]), solved=len(solved[-1]),
                       pass_at_1=len(first[-1])/tasks, pass_at_5=len(solved[-1])/tasks,
                       timeout=outcome['timeout'], generation_limit=outcome['generation_limit'],
                       tb_incompat=outcome['tb_incompat'], evaluation_error=outcome['evaluation_error'])
        row.update({side+'_'+k: v for k, v in metrics.items()})
    row.update(paired_counts(*solved), neither=tasks-len(solved[0] | solved[1]))
    row.update({'first_'+k: v for k, v in paired_counts(*first).items()})
    row['first_neither'] = tasks - len(first[0] | first[1])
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
            info[side+'_rtl'] = sum(r[side+'_emitted_rtl'] for r in samples)
        for mode in ('functional', 'strict'):
            solved = tuple(info[k+'_'+mode+'_passes'] > 0 for k in ('base', 'new'))
            info[mode+'_pair'] = {(False, True): 'gained', (True, False): 'lost',
                                  (True, True): 'both', (False, False): 'neither'}[solved]
        questions.append(info)

    summary = [summarize(s, mode, paired) for mode in ('functional', 'strict') for s in SUITES]
    output.mkdir(exist_ok=True, parents=True)
    write_csv(output/'comparison.csv', summary)
    write_csv(output/'paired_tasks.csv', questions)
    write_csv(output/'paired_samples.csv', list(paired.values()))
    old, cur = labels
    same = sum(r['prompt_equal'] for r in questions)
    lines = [f'# {old} 与 {cur} 的逐题对比', '',
             f'按题库、题号和种子配对了 {len(lp)} 题、{len(a):,} 个样本对。各表均按 {old} → {cur} 的顺序展示。',
             'pass@1 只看每题编号 0 的样本，pass@5 看编号 0–4 的五份样本中是否至少一份通过。'
             '两项均按题数计算。超时、测试台异常和未生成 RTL 均计为未通过。', '',
             '## 功能仿真与严格评分', '',
             '|题库与口径|pass@1|变化（百分点）|pass@5|变化（百分点）|',
             '|---|---:|---:|---:|---:|']

    def pair(key, fmt=''):
        return ' → '.join(format(r[side+'_'+key], fmt) for side in ('base', 'new'))

    for r in summary:
        label = SUITES[r['suite']] + (' 严格' if r['mode']=='strict' else '')
        lines.append(f"|{label}|{pair('pass_at_1','.2%')}|{r['delta_pass_at_1_pp']:+.2f}|"
                     f"{pair('pass_at_5','.2%')}|{r['delta_pass_at_5_pp']:+.2f}|")
    lines += ['', '首份通过数、五次内通过题数、各轮合计通过样本数和失败原因见[汇总 CSV](comparison.csv)。']
    lines += ['', '## 可比性', '', f'两次清单中 {same}/{len(lp)} 道题的提示词 SHA-256 一致。', '',
              f'|配置|{old}|{cur}|', '|---|---|---|']
    changed = []
    for key in sorted((left.keys() | right.keys()) - {'scripts', 'prompts'}):
        values = [json.dumps(m.get(key), sort_keys=True, ensure_ascii=False) for m in (left, right)]
        if key == 'replay':
            values = [json.dumps({'sha256': m['replay']['sha256']}) if m.get('replay') else 'null'
                      for m in (left, right)]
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
    lines += ['', '[汇总 CSV](comparison.csv) · [逐题得失](paired_tasks.csv) · [逐样本状态](paired_samples.csv)']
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
