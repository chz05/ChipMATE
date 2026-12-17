"""Independent RTL/specification generation. Scoring belongs to dual_score.py only."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sys
import shutil
import subprocess
import tempfile

import dual_checks as check
from dual_checks import Invalid, put
import paired_agents as pair
from paired_agents import read, seal, sha
from proof_pilot import question, lean_prompt

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'runs/dual_ve'
# Up to three independent designs/specifications, including the initial pair.
ROUNDS = 3
SEED = 42


def inputs():
    # Pre-separated public inputs, never a corpus row or a benchmark test.
    data = read(pair.pr.OUT / 'inputs.json')
    pair.pr.jobs(data)
    return data


def livehd(folder, code, step=False):
    driver = ROOT/'livehd_import/livehd_import.py'
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/'Design.sv').write_text(code)
        env = dict.fromkeys(('HOME', 'TMPDIR', 'TMP', 'TEMP'), tmp)
        env.update(PATH=os.environ['PATH'], LIVEHD_EMITTER=os.environ['LIVEHD_EMITTER'])
        cmd = [sys.executable, '-B', driver, 'Design.sv', 'Circuit.lean']
        if step:
            cmd.append('--step')
        proc = subprocess.run(cmd, cwd=work, env=env, capture_output=True, timeout=40)
        if proc.returncode or not (work/'Circuit.lean').exists():
            detail = pair.sim.diagnostic(proc)
            if re.search('FileNotFoundError|ModuleNotFoundError|Traceback|Permission denied', detail):
                raise RuntimeError(detail)
            raise Invalid(detail[:440])
        return (work/'Circuit.lean').read_text().strip()


def routes(sig):
    if sig.clock:
        return [('livehd_step', lambda p, s: livehd(p, s, step=True)),
                ('sparkle_step', lambda p, s: check.sparkle(p, s, step=True))]
    return [('livehd', livehd), ('sparkle', check.sparkle)]


def step_hint(sig):
    if sig.clock:
        return ('\nDescribe one rising-edge transition. p_previous packs all visible outputs '
                'before the edge in the stated output order. Return all outputs after the edge. '
                'Never assume a zero initial state. If additional hidden state, an asynchronous '
                'event or another edge is essential, answer UNSUPPORTED.\n')
    return '\nCombinational function only. If state is required, answer UNSUPPORTED.\n'


def spec_requests(item, sig, feedback):
    """Three independent readings by the Lean model. No RTL or other replies."""
    notes = step_hint(sig)
    if feedback:
        notes += '\nReconsider the requirements after this diagnostic.\n' + feedback[:900]
    law = (lean_prompt(item, sig, spec=True) + notes +
           '\nAs an independent mathematical check derive an exact output law '
           'for every input. Use a direct mathematical identity or truth table. '
           'Emit the right-hand side alone, packed exactly as instructed.')
    spec = (lean_prompt(item, sig) + notes +
            '\nFormalize the required function spec. Only return its Lean expression.')
    tests = (question(item) + notes +
             '\nIndependently compute the expected outputs at these boundary inputs. '
             'Use unsigned integer values. Concatenate all output fields MSB first in the order '
             + json.dumps(sig.outputs) + '. Input rows in order are ' +
             json.dumps(check.corners(sig)) +
             '. Return ONLY a JSON array of decimal integers, one packed result per input. '
             'No labels, code, or prose.')
    return dict(spec=spec, law=law, boundary=tests)


def v_request(item, sig, previous, feedback):
    restrictions = ('\nUse exactly the given port order and widths in one synthesizable '
                    'TopModule. Use ANSI ports, explicit widths and no submodule instances. ')
    if sig.clock:
        restrictions += ('When the outputs are the state, update the output registers directly '
                         'using nonblocking assignments. Preserve the specified edge and resets.')
    else:
        restrictions += ('Prefer direct continuous assignments with explicit operand widths. '
                         'Implement every required output. Avoid X/Z literals.')
    return pair.prompts.build_v_prompt(question(item) + restrictions, int(bool(feedback)),
                                      [previous] if previous else [], feedback)


@lru_cache(maxsize=1)
def lean_tokenizer():
    from tokenizers import Tokenizer
    return Tokenizer.from_file(str(Path(os.environ['MODEL_ROOT'])/'tokenizer.json'))


def within_context(prompt):
    # Leave room for the chat template and the entire completion.
    budget = 32768 - pair.PARAMS['max_tokens'] - 256
    return len(prompt.encode()) <= budget or len(lean_tokenizer().encode(prompt).ids) <= budget


def proof_request(sig, circuit, spec, retry=''):
    tactic = ('decide +kernel' if check.bits(sig) <= 8
              else 'intros\n  unfold circuit spec\n  bv_decide')
    return ('Complete the following fixed Lean 4 theorem. Give only its proof body in '
            'one lean code block. The functions are fixed. No declarations, admissions, '
            'axioms, imports, changes to the statement, or commentary. '
            'Choose a proof using intros and rfl for definitional equality, decide +kernel for a small closed goal, or intros, unfold circuit spec, and bv_decide. Use one tactic per line. A suitable strategy here is\n  '
            + tactic + '\n' + retry + '\n' + circuit + spec + '\n' + check.goal(sig))


def judge_prompt(item, sig, witness):
    return (question(item) + step_hint(sig) + '\nJudge a reproducible disagreement. '
            'Independently derive the expected output from the original requirement. '
            'The labels rtl and spec refer to two proposed outcomes. '
            'Reply with one JSON object containing "fault" (RTL, SPEC, or AMBIGUOUS), '
            '"expected" (a single unsigned decimal integer packed MSB first in output order '
            + json.dumps(sig.outputs) + '), and "reason" (a short derivation). '
            'If both answers could be wrong or the requirement is unclear, use AMBIGUOUS. '
            'Do not produce code.\n' + json.dumps(witness))


def decide(sig, witness, replies):
    """Accept only two independently justified, agreeing, value-consistent diagnoses."""
    expected = dict(RTL=check.packed(sig, witness['spec']), SPEC=check.packed(sig, witness['rtl']))
    if set(replies) != {'V', 'L'} or expected['RTL'] == expected['SPEC']:
        return 'AMBIGUOUS'
    votes = []
    for raw in replies.values():
        try:
            vote = check.json_answer(raw)
            fault = vote.get('fault')
            if (fault not in expected or
                    check.unpack_answer(sig, vote.get('expected')) != expected[fault] or not isinstance(vote.get('reason'), str)
                    or not vote['reason'].strip()):
                return 'AMBIGUOUS'
        except (ValueError, TypeError, AttributeError):
            return 'AMBIGUOUS'
        votes.append(fault)
    return votes[0] if len(set(votes)) == 1 else 'AMBIGUOUS'


def specifications(folder, sig, texts):
    if any('UNSUPPORTED' in t for t in texts.values()):
        raise Invalid('Specification cannot be represented as an observable single-step law')
    spec = check.expression(sig, texts['spec'])
    law = check.expression(sig, texts['law'])
    tests = check.boundary_values(sig, texts['boundary'])
    return check.sanity(folder, sig, spec, law, tests)


def run_task(out, key, item, agents):
    sig = check.interface(item)
    root = out / 'work' / key
    history = []
    first = candidate = ''
    spec = model = None
    v_error = l_error = ''
    status = 'unresolved'
    for idx in range(ROUNDS):
        folder = root / str(idx)
        folder.mkdir(parents=True, exist_ok=True)
        def ask(k, name, prompt, offset):
            return agents[k].submit(folder/(name+'.json'), prompt, SEED + idx*20 + offset)
        req = {}
        row = dict(index=idx, requested=[])
        history.append(row)
        if model is None:
            row['requested'].append('RTL')
            req['rtl'] = ask('V', 'rtl', v_request(item, sig, candidate, v_error), 0)
        if spec is None:
            row['requested'].append('SPEC')
            for j, (name, prompt) in enumerate(spec_requests(item, sig, l_error).items()):
                req[name] = ask('L', name, prompt, j + 1)
        answers = {name: f.result() for name, f in req.items()}
        if 'rtl' in answers:
            # The first answer goes only to the separate, blind baseline arm.
            if idx == 0:
                first = check.compat.normalize(pair.prompts.extract_verilog(answers['rtl']), 'TopModule')
                if first:
                    first += '\n'
            try:
                candidate = check.rtl(answers['rtl'])
                model = check.translate(folder, sig, candidate, routes(sig))
                row['importer'] = model[2]
                row['rejected_imports'] = model[3]
            except (Invalid, subprocess.TimeoutExpired) as e:
                v_error = str(e)[:990] or 'RTL import timed out'
                row['rtl_error'] = v_error
        if 'spec' in answers:
            try:
                spec = specifications(folder, sig, {k:answers[k] for k in ('spec','law','boundary')})
                row['self_check'] = True
            except (Invalid, subprocess.TimeoutExpired) as e:
                l_error = str(e)[:720] or 'Specification check timed out'
                row['spec_error'] = l_error
        if spec is None or model is None:
            status = ('neither_ready' if not spec and not model else
                      'spec_unchecked' if not spec else 'rtl_untranslated')
            continue
        # Artifacts were independently fixed. Only now may the prover see both.
        rtl_y, circ, route, _ = model
        spec_y, defn = spec
        row['importer'] = route
        put(folder/'Design.sv', candidate)
        put(folder/'Circuit.lean', circ)
        put(folder/'SpecFunction.lean', defn)
        retry = ''
        for p in range(2):
            prompt = proof_request(sig, circ, defn, retry)
            if not within_context(prompt):
                row['proof_error'] = 'Proof context exceeded'
                continue
            reply = ask('L', 'proof_' + str(p), prompt, 4+p).result()
            proofdir = folder / f'check_{p}'
            proofdir.mkdir(exist_ok=True)
            put(proofdir/'Design.sv', candidate)
            try:
                witness = check.prove(proofdir, sig, circ, defn, reply, rtl_y, spec_y)
                row['proof_attempt'] = p
                break
            except Invalid as e:
                retry = 'Proof checker diagnostic: ' + str(e)[:600]
                row['proof_error'] = retry
        else:
            status = 'inconclusive'
            break
        if witness is None:
            status = 'proved'
            break
        row['witness'] = witness
        prompt = judge_prompt(item, sig, witness)
        judges = {k:ask(k, 'judge_' + k, prompt, 7) for k in ('V','L')}
        blame = decide(sig, witness, {k:f.result() for k,f in judges.items()})
        row['fault'] = blame
        if blame == 'AMBIGUOUS':
            status = 'ambiguous'
            break
        status = 'counterexample'
        evidence = ('Both independent diagnoses identify a ' + blame +
                    ' error on this replayed witness. Re-derive a general solution from the '
                    'requirements. Never special-case the witness.\n' + json.dumps(witness))
        if blame == 'RTL':
            model, v_error = None, evidence
        else:
            spec, l_error = None, evidence + '\nPrevious specification: ' + defn[:750]
    dest = out/'submissions'/key
    dest.mkdir(parents=True, exist_ok=True)
    record = dict(status=status, first=None, verified=None, history=history,
                  kind='step' if sig.clock else 'comb', input_bits=check.bits(sig))
    for name, code in [('first', first), ('verified', candidate if status=='proved' else '')]:
        if code:
            path = dest/(name + '.sv')
            put(path, code)
            record[name] = sha(path)
        elif (dest/(name + '.sv')).exists():
            raise RuntimeError('Unexpected submission')
    record['artifacts'] = {str(f.relative_to(root)):sha(f) for f in sorted(root.rglob('*')) if f.is_file()}
    seal(root.parent/f'{key}.json', record)
    return record


def manifest(data):
    scripts = ['dual_agent.py', 'dual_checks.py', 'DualStep.lean', 'DualImport.lean',
               'livehd_import/livehd_import.py', 'livehd_import/lean_cell.cpp',
               'proof_pilot.py', 'proof_kernel.py', 'paired_agents.py', 'mate_sim.py',
               'chipmate_v_compat.py', 'isolated.py', 'isolated_exec.c', 'rtlflow.py',
               'plan_review.py', '../../chipmate/prompts.py', '../../chipmate/cross_verify.py']
    tools = {k:sha(Path(os.environ[k])) for k in ('LEAN_BIN','LIVEHD_EMITTER')}
    tools.update({k:sha(Path(shutil.which(k))) for k in ('iverilog','vvp','yosys')})
    tools['lean_tokenizer'] = sha(Path(os.environ['MODEL_ROOT'])/'tokenizer.json')
    tools['sparkle_verify'] = sha(Path(os.environ['DUAL_IMPORT'])/'Tools/SVParser/VerifyEmit.olean')
    return dict(ids=sorted(data), inputs_sha256=sha(pair.pr.OUT/'inputs.json'),
                roles={k:list(pair.MODELS[k]) for k in ('V','L')},
                params=pair.PARAMS, seed=SEED, rounds=ROUNDS, tools=tools,
                scripts={n:sha(ROOT/n) for n in scripts})


def generate(out, workers):
    out.mkdir(exist_ok=True, parents=True)
    pair.space(out)
    with ExitStack() as pool:
        lock = pool.enter_context((out/'lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if any((out/k).exists() for k in ('frozen.json', 'scoring.json', 'scores.json')):
            raise RuntimeError('Generation is closed')
        data = inputs()
        config = manifest(data)
        seal(out/'manifest.json', config)
        agents = {k:pair.Inference(k, pool) for k in ('V','L')}
        threads = pool.enter_context(ThreadPoolExecutor(workers))
        jobs = {threads.submit(run_task, out, k, v, agents):k for k,v in sorted(data.items())}
        records = {}
        for job in as_completed(jobs):
            k = jobs[job]
            try:
                records[k] = job.result()
            except BaseException:
                for f in jobs:
                    f.cancel()
                print('Unfinished', k, flush=True)
                raise
            print(f'{len(records)}/{len(data)}', k, records[k]['status'], flush=True)
        if config != manifest(inputs()) or records.keys() != data.keys():
            raise RuntimeError('Inputs changed during generation')
        for k, record in records.items():
            for path, h in record['artifacts'].items():
                if sha(out/'work'/k/path) != h:
                    raise RuntimeError('Artifact changed')
        seal(out/'frozen.json', dict(manifest=sha(out/'manifest.json'), tasks=records))
        print(Counter(r['status'] for r in records.values()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--workers', type=int, default=24)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    if args.check:
        print('Public tasks', len(manifest(inputs())['ids']))
    else:
        generate(args.out.resolve(), args.workers)
