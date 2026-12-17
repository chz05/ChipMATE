/-
  lean --run DualStep.lean Design.sv Circuit.lean
  One rising edge, two-state inputs. The current outputs are the complete
  state, packed in port order (first port most significant). No implicit
  power-on value is assumed. Cross-check the result against the original RTL.
-/
import Tools.SVParser
import Tools.SVParser.VerifyEmit

open Lean Lean.Elab.Command
open Tools.SVParser Tools.SVParser.VerifyEmit

namespace DualStep

/-- Render only syntax built by Sparkle's BitVec denotation. Its quotations
    include anonymous syntax markers and use v_ for external references. -/
private partial def render (refs : List (String × String)) : Syntax → Except String String
  | .missing => .error "missing term in output cone"
  | .atom _ t => .ok t
  | .node _ _ args => do
    let children ← args.toList.mapM (render refs)
    pure (String.intercalate " " (children.filter (!·.isEmpty)))
  | .ident _ _ n _ => do
    let name := n.eraseMacroScopes
    if name.isAnonymous then return ""
    if let some (_, value) := refs.find? (fun (p,_) => name == (varIdent p).getId) then
      return value
    if name.toString.startsWith "v_" then throw "unexpected internal reference"
    return name.toString

/-- The Sparkle lexer maps x/z bits to zero. Reject such literals up front. -/
private def hasUnknown (text : String) : Bool :=
  ((text.toLower.splitOn "'").drop 1).any fun part =>
    let token := part.toList.dropWhile (fun c => c == 's' || c == 'b' || c == 'h' || c == 'd')
    let digits := token.dropWhile Char.isWhitespace |>.takeWhile
      (fun c => c.isAlphanum || c == '_' || c == '?')
    digits.any fun c => c == 'x' || c == 'z' || c == '?'

private def isClock (n : String) := n == "clk" || n == "clock"

/-- No hidden storage, mixed update styles, partial writes, or event controls. -/
private partial def targets (stmts : List AST.SVStmt) : Except String (List String) := do
  let mut names := []
  for stmt in stmts do
    match stmt with
    | .nonblockAssign (.ident n) _ => names := n :: names
    | .ifElse _ t e => names := (← targets t) ++ (← targets e) ++ names
    | .caseStmt _ arms fallback =>
      for (_, body) in arms do names := (← targets body) ++ names
      names := (← targets (fallback.getD [])) ++ names
    | _ => throw "expected whole-output nonblocking assignment, if or case"
  return names.eraseDups

private def lower (text : String) : Except String Sparkle.IR.AST.Module := do
  if hasUnknown text then throw "unsupported X/Z or wildcard literal"
  let src ← Lexer.run (do
    Lexer.ws
    let m ← Tools.SVParser.Parser.parseModule
    Lexer.ws
    if (← Lexer.peekChar).isSome then throw "trailing text after module"
    pure m) text
  unless src.name == "TopModule" do throw "expected TopModule"
  let inputs := (src.ports.filter (·.dir == .input)).map (·.name)
  let outputs := (src.ports.filter (·.dir == .output)).map (·.name)
  let [clk] := inputs.filter isClock | throw "expected exactly one clk or clock input"
  let names := inputs ++ outputs
  unless !outputs.isEmpty && names.eraseDups.length == names.length do
    throw "missing outputs or duplicate ports"
  for p in src.ports do
    unless !p.name.isEmpty && p.name.all (fun c => c.isAlphanum || c == '_') do
      throw "unsupported port identifier"
    if p.dir == .inout || p.isSigned || p.name == "previous" || p.name.startsWith "_reg_" ||
       p.name == "_no_rst" then throw "unsupported or reserved port"
  let mut driven := []
  let mut items := []
  for item in src.items do
    match item with
    | .alwaysBlock [.posedge c] body =>
      if c != clk then throw "expected a shared clock"
      let ts ← targets body
      for n in ts do
        unless outputs.contains n && !driven.contains n do
          throw "hidden state or multiple procedural drivers"
      driven := ts ++ driven
      -- Keep synchronous reset in the nonblocking update mux. Sparkle
      -- can factor a top-level reset branch into register metadata that
      -- conesOf alone would miss. A true guard prevents this extraction.
      let guarded := AST.SVStmt.ifElse (.lit (.binary (some 1) 1)) body []
      items := AST.SVModuleItem.alwaysBlock [.posedge c] [guarded] :: items
    | .wireDecl n _ _ | .contAssign (.ident n) _ =>
      if names.contains n || n.startsWith "_reg_" || n == "_no_rst" then
        throw "unsupported wire or driver"
      items := item :: items
    | .paramDecl .. => items := item :: items
    | _ => throw "expected a positive-edge register with synchronous controls"
  unless outputs.all (driven.contains ·) do throw "each output must be a state register"
  let m ← Lower.lowerModule { src with items := items.reverse }
  unless inputs == m.inputs.map (·.name) && outputs == m.outputs.map (·.name) do
    throw "changed port order"
  let wt := widthTable m
  unless wt.get? clk == some 1 do throw "clock must be one bit"
  for stmt in m.body do
    match stmt with
    | .assign .. => pure ()
    | .register _ c ("_no_rst", .synchronous) _ _ =>
      if c != clk then throw "unexpected clock"
    | _ => throw "unexpected register metadata or unsupported storage"
  -- Lowering an output reg may add a redundant q = q driver alongside
  -- the q = _reg_q alias. Remove only self aliases of checked outputs.
  let body := m.body.filter fun stmt => match stmt with
    | .assign n (.ref r) => !(n == r && outputs.contains n)
    | _ => true
  return { m with body }

private abbrev IRExpr := Sparkle.IR.AST.Expr

/-- Align common unsized unsigned constants, never silently truncate bits. -/
private def literalAt (e : IRExpr) (w : Nat) : IRExpr :=
  match e with
  | .const v 32 =>
    if w > 0 && w < 32 && v ≥ 0 && v.toNat < 2^w then .const v w else e
  | _ => e

-- Width context matters. An unsized increment stored into an N-bit
-- register may use N-bit arithmetic, but the same increment nested in
-- a comparison or a slice has a different Verilog meaning.
private partial def align (wt : Std.HashMap String Nat) (expr : IRExpr)
    (target : Option Nat := none) :
    Except String IRExpr := do
  match expr with
  | .op .mux [c,t,e] =>
    let c ← align wt c
    let t ← align wt t target
    let e ← align wt e target
    unless (← widthOf wt c) == 1 do throw "expected a one-bit branch condition"
    let t := literalAt t (target.getD 0)
    let e := literalAt e (target.getD 0)
    unless (← widthOf wt t) == (← widthOf wt e) do throw "unsupported mux widths"
    pure (.op .mux [c,t,e])
  | .op op [a,b] =>
    let a ← align wt a
    let b ← align wt b
    if [.shl,.shr,.asr].contains op then return .op op [a,b]
    let cmp := [.eq,.lt_u,.le_u,.gt_u,.ge_u].contains op
    let ring := [.add,.sub,.mul,.and,.or,.xor].contains op
    let canNarrow := fun x w => (cmp && (match x with | .ref _ => true | _ => false)) ||
      (ring && target == some w)
    let wa ← widthOf wt a
    let wb ← widthOf wt b
    let a := if canNarrow b wb then literalAt a wb else a
    let b := if canNarrow a wa then literalAt b wa else b
    unless (← widthOf wt a) == (← widthOf wt b) do throw "unsupported operand widths"
    pure (.op op [a,b])
  | .op op es => pure (.op op (← es.mapM (fun x => align wt x)))
  | .slice e hi lo => pure (.slice (← align wt e) hi lo)
  | .concat es => pure (.concat (← es.mapM (fun x => align wt x)))
  | e => pure e

private def emit (m : Sparkle.IR.AST.Module) : CommandElabM String := do
  let wt := widthTable m
  let (regs, outs) ← IO.ofExcept (conesOf m)
  unless regs.length == m.outputs.length do throwError "state does not match outputs"
  let data := m.inputs.filter (fun p => !isClock p.name)
  let total := m.outputs.foldl (fun n p => n + p.ty.bitWidth) 0
  let mut refs := data.map (fun p => (p.name, "p_" ++ p.name))
  let mut lo := total
  for p in m.outputs do
    let n := "_reg_" ++ p.name
    let w := p.ty.bitWidth
    unless outs.lookup p.name == some (.ref n) && wt.get? n == some w && w > 0 do
      throwError "output {p.name} is not a direct register"
    lo := lo - w
    let part := if w == total then "p_previous" else s!"(BitVec.extractLsb' {lo} {w} p_previous)"
    refs := (n, part) :: refs
  let mut body := ""
  for p in m.outputs do
    let some expr := regs.lookup ("_reg_" ++ p.name) | throwError "missing output register"
    let expr ← IO.ofExcept (align wt expr (some p.ty.bitWidth))
    unless (← IO.ofExcept (widthOf wt expr)) == p.ty.bitWidth do
      throwError "unsupported width for {p.name}"
    let term ← denote wt expr
    let rhs ← IO.ofExcept (render refs term.raw)
    body := if body.isEmpty then rhs else s!"({body} ++ {rhs})"
  let params := String.join (data.map fun p => s!" (p_{p.name} : BitVec {p.ty.bitWidth})")
  return s!"def circuit{params} (p_previous : BitVec {total}) : BitVec {total} := {body}\n"

end DualStep

def main (args : List String) : IO Unit := do
  let [src, dst] := args | throw (IO.userError "expected Design.sv Circuit.lean")
  let m ← IO.ofExcept (DualStep.lower (← IO.FS.readFile src))
  -- Sparkle.denote builds syntax in CommandElabM. An empty environment
  -- suffices here and no source from the model is elaborated as Lean.
  let ctx : Lean.Elab.Command.Context :=
    { fileName := src, fileMap := default, snap? := none, cancelTk? := none }
  let st := mkState (← Lean.mkEmptyEnvironment)
  match ← ((DualStep.emit m).run ctx).run' st |>.toBaseIO with
  | .ok text => IO.FS.writeFile dst text
  | .error err => throw (IO.userError (← err.toMessageData.toString))
