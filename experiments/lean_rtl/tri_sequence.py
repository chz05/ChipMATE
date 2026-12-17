"""Lift a checked visible-state step theorem to all finite synchronous traces."""
from tri_inputs import check, require


def source(sig, proof):
    """Each trace starts with the same arbitrary state. Its list contains post-edge outputs."""
    width = sum(w for _,w in sig.outputs)
    require(sig.clock and sig.inputs[-1]==('previous',width),'Expected visible-state step')
    marker = '\n#print axioms verified\n'
    require(proof.endswith(marker) and check.goal(sig) in proof, 'No step theorem')
    ports = sig.inputs[:-1]
    stimulus = ' × '.join([f'BitVec {w}' for _,w in ports]+['Unit'])
    args = ''.join(' x'+'.2'*i+'.1' for i in range(len(ports)))
    return proof[:-len(marker)] + f"""

abbrev Stimulus := {stimulus}
abbrev StateBits := BitVec {width}
abbrev Update := StateBits → Stimulus → StateBits
def implementation : Update := fun q x => circuit{args} q
def requirement : Update := fun q x => spec{args} q

def outputs (f : Update) (q : StateBits) : List Stimulus → List StateBits
  | [] => []
  | x :: xs => f q x :: outputs f (f q x) xs

theorem all_steps (initial : StateBits) (xs : List Stimulus) :
    outputs implementation initial xs = outputs requirement initial xs := by
  have eq : implementation = requirement := by
    funext q x
    exact verified{args} q
  rw [eq]

#print axioms all_steps
"""


def verify(sig, proof):
    result = source(sig, proof)
    rc, log = check.lean._check(result)
    require(rc==0 and log.startswith("'all_steps' ") and
            check.lean._trusted(log.replace("'all_steps'", "'verified'", 1)),
            'Failed to lift the visible-state equality')
    return result
