"""Select native Verilog using independent Python traces and replay Lean witnesses."""
from dataclasses import dataclass, replace

import chipmate_v_compat as compat
from dual_checks import packed
import mate_sim as sim
from chipmate.prompts import extract_python, extract_verilog


def _known(row, ports):
    return (isinstance(row, dict) and len(row) == len(ports)
            and all(type(v := row.get(k)) is int and v >= 0 and v.bit_length() <= width
                    for k, width in ports))


def _python(code, signal):
    # mate_sim projects onto output names and casts to int. Check the original
    # keys and values before that projection, inside the same isolated process.
    if not code:
        return None, 'Missing Python model'
    names = tuple(n for n, _ in signal.outputs)
    guard = f"""

class _OutputCheck:
    def __init__(self, cls=TopModule):
        global TopModule
        TopModule = cls  # preserve class references in the original methods
        self.model = cls()
    def eval(self, inputs):
        y = self.model.eval(inputs)
        if isinstance(y, dict) and (y.keys() != set({names!r}) or
                any(v is not None and not isinstance(v, int) for v in y.values())):
            return {{}}  # record a row of unknowns, including during reset
        return y
TopModule = _OutputCheck
"""
    return sim.python(code + guard, signal)


def _label(row, outputs, witness):
    if not _known(row, outputs):
        return 'unknown'
    if row == witness['rtl']:
        return 'rtl'
    return 'spec' if row == witness['spec'] else 'other'


@dataclass
class Pool:
    codes: list
    refs: list
    signal: sim.Signals
    vs: list
    ps: list
    scores: list
    pick: int

    def _ran(self, trace):
        rows, error = trace
        return error is None and rows is not None and len(rows) == len(self.signal.rows) - self.signal.offset

    def _counts(self, v):
        outs = self.signal.outputs
        return [sum(a == b and _known(a, outs) and _known(b, outs)
                    for a, b in zip(v[0], p[0], strict=True)) for p in self.ps if self._ran(p)]

    def _score(self, v):
        return sum(self._counts(v)) if self._ran(v) else -1

    def evaluate(self, code):
        v = sim.verilog(compat.normalize(code, self.signal.top), self.signal)
        return self._score(v), v

    def support(self, vsingle):
        if not self._ran(vsingle):
            return 0
        return self._counts(vsingle).count(len(vsingle[0]))

    def record(self):
        return dict(pick=self.pick, scores=list(self.scores),
                    support=[self.support(v) for v in self.vs],
                    v_failed=[not self._ran(v) for v in self.vs],
                    p_failed=[not self._ran(p) for p in self.ps])

    def _observed(self, sig, trace, inputs, previous):
        """Use adjacent observed post-edge outputs only. Never write model state."""
        if not self._ran(trace):
            return None
        rows, _ = trace
        answer = None
        for i in range(1, len(rows)):
            if self.signal.rows[self.signal.offset+i] != inputs:
                continue
            if not _known(rows[i-1], sig.outputs) or packed(sig, rows[i-1]) != previous:
                continue
            if not _known(rows[i], sig.outputs) or (answer is not None and answer != rows[i]):
                return None
            answer = rows[i]
        return answer

    def votes(self, sig, witness):
        ports = list(self.signal.inputs)
        if sig.clock:
            ports.append(('previous', sum(w for _, w in self.signal.outputs)))
        if (ports != sig.inputs or self.signal.outputs != sig.outputs
                or not _known(witness.get('inputs'), ports)
                or not all(_known(witness.get(k), sig.outputs) for k in ('rtl', 'spec'))
                or witness['rtl'] == witness['spec']):
            return ['unknown'] * len(self.refs)
        inputs = witness['inputs'].copy()
        if sig.clock:
            previous = inputs.pop('previous')
            return [_label(self._observed(sig, p, inputs, previous), sig.outputs, witness)
                    for p in self.ps]
        one = replace(self.signal, rows=[inputs], offset=0, tb='')
        votes = []
        for ref in self.refs:
            rows, error = _python(ref, one)
            row = rows[0] if error is None and rows and len(rows) == 1 else None
            votes.append(_label(row, sig.outputs, witness))
        return votes


def pool(item, vtexts, ptexts):
    if len(vtexts) != 3 or len(ptexts) != 3:
        raise ValueError('Expected three Verilog and three Python answers')
    signal = sim.stimuli(item['header'], 42)
    if signal.top != 'TopModule' or len(signal.rows) - signal.offset != 1000 or not signal.outputs:
        raise ValueError('Unexpected interface or stimulus count')
    codes = [compat.normalize(extract_verilog(t), signal.top) for t in vtexts]
    refs = [extract_python(t) for t in ptexts]
    vs = [sim.verilog(c, signal) for c in codes]
    ps = [_python(c, signal) for c in refs]
    result = Pool(codes, refs, signal, vs, ps, [], 0)
    result.scores = [result._score(v) for v in vs]
    result.pick = max(range(len(vs)), key=result.scores.__getitem__)
    if result.scores[result.pick] < 0:
        result.pick = next((i for i, c in enumerate(codes) if c), 0)
    return result
