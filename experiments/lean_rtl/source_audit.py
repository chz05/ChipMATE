"""Check saved Lean inputs and the hashes of the exact evaluator used for the run."""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

RUN=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parent/'runs/bf16_all'
manifest=json.loads((RUN/'manifest.json').read_text())
for name,sha in manifest['scripts'].items():
    p=RUN/'evaluator'/name
    if not p.exists():
        p=Path(__file__).resolve().parent/name
    if hashlib.sha256(p.read_bytes()).hexdigest()!=sha:
        raise ValueError('Source mismatch: '+name)

flags=[]
counts=Counter()
reserved=set("""structure inductive class universe variable attribute local scoped infix infixl infixr
prefix postfix macro_rules elab_rules run_elab run_meta run_cmd omit include public meta module
nonrec declare_syntax_cat binder_predicate unif_hint seal unseal add_decl_doc register_builtin_option
register_option grind_pattern initialize builtin_initialize example unsafe by sorry admit axiom syntax
elab macro partial import export where do deriving instance noncomputable mutual theorem def opaque abbrev
open set_option notation namespace section end command termination_by decreasing_by rec evaluate IO tactic
private protected""".split())
for path in RUN.glob('*/*/sample_*/Design.lean'):
    text=path.read_text()
    counts['files']+=1
    body=text.split(' :=\n',1)[1].split('\n\n#writeVerilogDesign',1)[0]
    names=set(re.findall(r"[a-zA-Z_][a-zA-Z_0-9']*",body))
    issue=sorted(names & reserved)
    if not text.endswith('#writeVerilogDesign leanCircuit "raw.sv"\n') or re.search(r'(?<![0-9])#|#(?![0-9])',body):
        issue.append('unexpected command syntax')
    if not all(ch in " \t\n\r_.#'():=-+*%&|^~<>" or ch.isascii() and ch.isalnum() for ch in body):
        issue.append('unknown punctuation')
    if issue:
        flags.append({'file':str(path.relative_to(RUN)),'findings':issue})
    if re.search(r'\blet\s+at\b',body):
        counts['let_at']+=1
data={'script_hashes':'pass','scan':dict(counts),'command_candidates':flags}
(RUN/'source_audit.json').write_text(json.dumps(data,indent=2)+'\n')
print(data)
if flags:
    raise SystemExit(1)
