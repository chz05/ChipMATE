"""Join the published decisions with the reviewed annotations. No model or grading access."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOC = HERE.parents[1] / 'CEGIS_DIAGNOSIS.md'
SUITES = {'vev2': 'VerilogEval V2', 'rtllm': 'RTLLM V2', 'chipbench': 'ChipBench-SC', 'cvdp': 'CVDP'}
OUTCOMES = {
    'A1': '原版通过，Lean 也已证明',
    'A2': '原版通过，有规格但未证成，未触发修复',
    'A3': '原版通过，缺少可用规格',
    'A4': '原版通过，尝试修复后回退',
    'A5': '原版未通过，正式采纳修复后通过',
    'B1': '原版未通过，缺少可用规格',
    'B2': '原版未通过，有规格，未证成，也没有可用反例',
    'B3': '原版未通过，Lean 却已证明',
    'B4': '原版未通过，触发修复后仍用原版',
    'B5': '原版通过，采纳修改后失败',
}
FAMILIES = {
    'F1': ('公开需求', ['措辞歧义', '行为缺失', '复位、初态或时序未明确', '测试超出公开需求']),
    'F2': ('需求转 Lean', ['数学逻辑误读', '常量、符号、位宽误读', '端口或位序映射错误',
                         '状态转移错误', '复位、延迟或时钟错误', '边界遗漏', '两份规格共同误读']),
    'F3': ('规格生成与筛选', ['两路均被截断', '格式、语法或类型检查失败', '明确返回不支持',
                          '两路规格未能证明一致']),
    'F4': ('RTL 设计', ['组合逻辑', '状态机或寄存器更新', '接口、位宽或排列', '时序、复位或延迟',
                     '语法、非法赋值、驱动问题']),
    'F5': ('Python 与配对验证', ['Python 误读', 'Python 与 RTL 共享具体错误', '时序或位向量模拟错误',
                             '采样覆盖不足']),
    'F6': ('RTL 转 Lean', ['语法、算子或前端限制', '未知值或高阻态', '时钟、复位、隐藏状态',
                          '转换后行为与原生 RTL 不同']),
    'F7': ('形式证明', ['状态编码不匹配', '缺少归纳关系或不变量', '求解超时或复杂度过高', '只证有限步']),
    'F8': ('反例与归因', ['反例无法在 RTL 复现', '反例状态不可达', '三方给出不同结果']),
    'F9': ('修复', ['重复生成已有设计', '修复后引入新问题', '多轮后仍有旧反例', '有效修复被 Python 否决']),
    'F10': ('评测与环境', ['测试台不兼容', '仿真超时', '工具或运行异常', '评测与内部语义可能不同']),
}
OTHER = {'OK': '原版有完整证明', 'FIX': '修复后通过', 'VETO': '复查拒绝了会退化的修改',
         'R': 'RTL 修复输出截断', 'U': '证据不足'}
CODES = {f'{family}.{i}': title for family, (_, items) in FAMILIES.items()
         for i, title in enumerate(items, 1)}
CODES['F3.M'] = '两路终止原因不同'
CODES.update(OTHER)
PAIR = {'full': '全同', 'partial': '有差异', 'sv_error': 'RTL 异常', 'py_error': 'Python 异常',
        'meta_error': '提取异常'}
VERDICT = {'pass': '通过', 'mismatch': '不符', 'tb_incompat': '不兼容',
           'compile_fail': '编译失败', 'timeout': '超时'}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(filename):
    with (HERE / filename).open(encoding='utf-8', newline='') as source:
        rows = list(csv.DictReader(source))
    data = {r['task']: r for r in rows}
    require(len(rows) == len(data), f'Duplicate in {filename}')
    return data


def outcome(main, proof):
    baseline = main['baseline'] == 'pass'
    final = main['final'] == 'pass'
    if main['reason'] == 'accepted':
        require(baseline != final and main['statuses'].endswith('proved|proved'), main['task'])
        return 'A5' if final else 'B5'
    require(main['baseline'] == main['final'], main['task'])
    if main['reason'] != 'inactive':
        return 'A4' if final else 'B4'
    if proof['witness_spec'] == '0':
        require(proof['witness_proved'] == proof['layout_selected'] == '0', main['task'])
        return 'A3' if final else 'B1'
    # A certificate for a different pool member must never be credited to V+P.
    require(proof['baseline'] == proof['witness'], main['task'])
    if '1' in (proof['witness_proved'], proof['layout_selected']):
        return 'A1' if final else 'B3'
    return 'A2' if final else 'B2'


def join():
    main, older, pilot, proof, notes, probe = map(read, [
        'full.csv', '../lean_select/tasks.csv', 'pilot.csv', '../lean_upgrade/tasks.csv',
        'diagnostics.csv', 'reset_probe.csv'])
    require(main.keys() == older.keys() == pilot.keys() == proof.keys() == notes.keys(), 'Task sets')
    require(Counter(k.split('/')[0] for k in main) ==
            dict(vev2=156, rtllm=33, chipbench=30, cvdp=78), 'Suite sizes')
    require(probe.keys() <= main.keys(), 'Reset task outside cohort')
    selected = set()
    for k, row in notes.items():
        m, old, p = main[k], older[k], proof[k]
        pool = old['outcomes'].split('|')
        require(old['native'] == p['baseline'] and pool[int(old['native'])] ==
                m['baseline'] == pilot[k]['baseline'], k)
        require((m['baseline'] == 'pass') == (p['baseline_pass'] == '1'), k)
        if (pool[int(old['native_lean'])] == 'pass') != (m['baseline'] == 'pass'):
            selected.add(k)
        group = outcome(m, p)
        require(group == row['outcome'] and row['confidence'] in ('确认', '疑似', '待定'), k)
        require(group not in ('A4','B4','B5','B3','B2','B1','A5') or row['evidence'], k)
        tags = row['secondary'].split(',') if row['secondary'] else []
        require(row['pair'] in PAIR and row['stage_detail'] and row['stage'] in CODES
                and row['primary'] in CODES and set(tags) <= CODES.keys()
                and not set(tags).intersection({row['primary'], row['stage']}), k)
        require((row['primary'] == 'U') == (row['confidence'] == '待定'), k)
        require((row['stage'] == 'OK') == (group in ('A1','B3')), k)
        if group in ('A3','B1'):
            require(row['stage'].startswith('F3.'), k)
        if m['reason'] == 'budget':
            require(m['last_witness'] == 'recurring' and int(m['repeats']) > 0 and
                    int(m['attempts']) == 10 and 'F9.1' in tags, k)
        if m['agreement_first']:
            require((row['pair'] == 'full') == (float(m['agreement_first']) == 1), k)
        if k in probe:
            z = probe[k]
            require(row['pair'] == 'full' and 0 <= float(z['pair_rate_after']) <= 1
                    and all(0 < int(z[f'outputs_{t}']) <= 1000 for t in ('before','after')), k)
        require(row['baseline'] == m['baseline'] and row['final'] == m['final']
                and row['edits'] == m['attempts']
                and row['pool_pass'] == str(int('pass' in pool))
                and row['final_proved'] == str(int(group in ('A1','A5','B3','B5'))), k)
        row.update(suite=k.split('/')[0], edits=int(m['attempts']), pool_pass='pass' in pool)
    gain = 'vev2/Prob069_truthtable1'
    loss = 'vev2/Prob106_always_nolatches'
    require(selected == {gain} and {k for k in main if main[k]['final'] != main[k]['baseline']}
            == {gain, loss} and notes[gain]['outcome'] == 'A5' and notes[loss]['outcome'] == 'B5',
            'Selection versus repair')
    require({k for k in pilot if pilot[k]['final'] != pilot[k]['baseline']} ==
            {'vev2/Prob143_fsm_onehot'}, 'Pilot')
    changes = json.loads((HERE / 'sensitivity.json').read_text())['changes']['relation']
    require(changes == {'chipbench/self_contain_Prob002_extraneous_items_sequence_detect':
                        {'baseline': 'mismatch', 'final': 'pass'}}, 'Sensitivity')
    return list(notes.values()), probe


def share(n, d):
    return f'{n}（{n/d:.2%}）'


def table(headers, lines):
    result = ['| ' + ' | '.join(headers) + ' |', '|' + '---|' * len(headers)]
    for cells in lines:
        require(len(cells) == len(headers), 'Column count')
        result.append('| ' + ' | '.join(str(s).replace('|', '&#124;') for s in cells) + ' |')
    return '\n'.join(result)


def outcomes(rows):
    count = Counter(r['outcome'] for r in rows)
    require(count == dict(zip(OUTCOMES, [108, 64, 15, 8, 1, 39, 39, 1, 21, 1])), count)
    return table(['分类', '最终结果', '占全部 297 题', *SUITES.values()], [
        [k, desc, share(count[k], len(rows)),
         *(sum(r['suite'] == s and r['outcome'] == k for r in rows) for s in SUITES)]
        for k, desc in OUTCOMES.items()])


def frequencies(rows, detailed):
    failures = [r for r in rows if r['final'] != 'pass']
    def group(tag):
        return tag if detailed else tag.split('.')[0]
    def counts(part, field):
        return Counter(group(r[field]) for r in part)
    primary, stage = counts(rows,'primary'), counts(rows,'stage')
    failed, stopped = counts(failures,'primary'), counts(failures,'stage')
    # Count each task once per tag, including its secondary annotations.
    related = Counter(t for r in rows for t in set(map(group,
                      [r['primary'], r['stage'], *filter(None, r['secondary'].split(','))])))
    names = CODES if detailed else {**{k: v[0] for k, v in FAMILIES.items()}, **OTHER}
    for tally in primary, stage, failed, stopped, related:
        require(tally.keys() <= names.keys(), 'Missing category')
    return table(['类别', '含义', '主因 / 297', '主因 / 101', '验证环节 / 297', '验证环节 / 101', '任一标记 / 297'],
                 [[key, title, share(primary[key], len(rows)), share(failed[key], len(failures)),
                   share(stage[key], len(rows)), share(stopped[key], len(failures)),
                   share(related[key], len(rows))] for key, title in names.items()])


def crosscheck(rows, probe):
    failures = [r for r in rows if r['final'] != 'pass']
    require(Counter(r['final'] for r in failures) ==
            dict(mismatch=83, compile_fail=13, timeout=3, tb_incompat=2), 'Verdicts')
    require(Counter(r['confidence'] for r in failures) == {'确认':90, '疑似':7, '待定':4}, 'Evidence')
    require(Counter(r['pair'] for r in rows) ==
            dict(full=183, partial=102, sv_error=9, py_error=2, meta_error=1), 'Pair counts')
    require(sum(r['edits'] for r in rows) == 171 and
            sum(r['baseline'] != 'pass' and r['pool_pass'] for r in rows) == 23, 'Activity')
    require(sum(r['baseline'] != 'pass' and r['pair']=='full' for r in rows)==25, 'Blind spots')
    require(len(probe) == 25 and sum(int(z['outputs_before']) == 1 for z in probe.values()) == 24
            and sum(float(z['pair_rate_after']) < 1 for z in probe.values()) == 19, 'Reset replay')
    require(sum(r['baseline'] != 'pass' and r['task'] in probe and
                float(probe[r['task']]['pair_rate_after']) < 1 for r in rows) == 12, 'Reset subset')
    for field, counts in [
            ('primary', {'F4':71, 'F5':19, 'F2':1, 'F1':2, 'F10':4, 'U':4}),
            ('stage', {'F3':44,'F6':34,'F4':7,'F7':5,'F9':7,'F2':1,'OK':1,'U':1,'R':1})]:
        require(Counter(r[field].split('.')[0] for r in failures) == counts, field)


def by_suite(rows):
    result = []
    for suite, label in [*SUITES.items(), ('all', '合计')]:
        group = [r for r in rows if suite in ('all', r['suite'])]
        n = len(group)
        result.append([label, n, share(sum(r['baseline']=='pass' for r in group), n),
                       share(sum(r['final']=='pass' for r in group), n),
                       share(sum(r['outcome'] in ('A2','A3','A4') for r in group), n),
                       share(sum(r['edits']>0 for r in group), n),
                       share(sum(r['baseline']!='pass' and r['pool_pass'] for r in group), n)])
    return table(['套件', '题数', 'V+P 通过', '最终通过', '沿用原版通过但原版无完整证明',
                  '触发修复', 'V+P 选错但池中有通过候选'], result)


def details(rows, probe):
    parts = []
    for suite, title in SUITES.items():
        group = [r for r in rows if r['suite'] == suite]
        lines = []
        for r in sorted(group, key=lambda z: (z['final']=='pass', z['task'])):
            task = r['task'].split('/', 1)[1]
            # Preserve the exact ID in the CSV. Remove common prefixes in the long Markdown tables.
            task = task.removeprefix('cvdp_copilot_').removeprefix('self_contain_')
            pair = PAIR[r['pair']]
            if r['task'] in probe:
                pair += '†'
            note = ' '.join(filter(None, [r['evidence'], r['stage_detail']]))
            if r['secondary']:
                note += ' 另见 ' + '、'.join(r['secondary'].split(','))
            lines.append([f'`{task}`', r['outcome'], VERDICT[r['final']], pair,
                          f"{r['primary']} · {r['confidence']}", r['stage'], note])
        parts.append(f'<details>\n<summary>{title} · {len(group)} 题</summary>\n\n' +
                     table(['题目','归类','最终','配对','主因与把握','验证环节','证据与次因'], lines) +
                     '\n\n</details>')
    return '\n\n'.join(parts)


def render(source):
    rows, probe = join()
    crosscheck(rows, probe)
    for name, body in [
            ('overview', by_suite(rows)), ('outcomes', outcomes(rows)),
            ('families', frequencies(rows, False)), ('codes', frequencies(rows, True)),
            ('details', details(rows, probe))]:
        start, end = f'<!-- {name} -->', f'<!-- /{name} -->'
        require(source.count(start) == source.count(end) == 1, name)
        before, _, tail = source.partition(start)
        _, marker, after = tail.partition(end)
        require(marker, name)
        source = before + start + '\n' + body + '\n' + end + after
    return source


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='refresh only the marked Markdown tables')
    args = parser.parse_args()
    source = DOC.read_text(encoding='utf-8')
    expected = render(source)
    if args.write:
        DOC.write_text(expected, encoding='utf-8')
    else:
        require(expected == source, 'Stale diagnostic tables')
    print('Verified 297 decisions, 101 non-passes, 25 reset probes and all Markdown tables.')
