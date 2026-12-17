/-
  lean --run DualImport.lean Design.sv Circuit.lean
  Pure combinational, two-state TopModule only. Keep the original Verilog
  for exhaustive Icarus comparison before using the generated definition.
-/
import Tools.SVParser
import Tools.SVParser.VerifyEmit

open Lean Lean.Elab.Command
open Tools.SVParser Tools.SVParser.VerifyEmit

namespace DualImport

/-- Render only syntax built by Sparkle's BitVec denotation. Its quotations
    include anonymous syntax markers and use v_ for external references. -/
private partial def render (inputs : List String) : Syntax → Except String String
  | .missing => .error "missing term in output cone"
  | .atom _ t => .ok t
  | .node _ _ args => do
    let children ← args.toList.mapM (render inputs)
    pure (String.intercalate " " (children.filter (!·.isEmpty)))
  | .ident _ _ n _ => do
    let name := n.eraseMacroScopes
    if name.isAnonymous then return ""
    if let some port := inputs.find? (fun p => name == (varIdent p).getId) then
      return "p_" ++ port
    if name.toString.startsWith "v_" then throw "unexpected internal reference"
    return name.toString

/-- The Sparkle lexer maps x/z bits to zero. Reject such literals up front. -/
private def hasUnknown (text : String) : Bool :=
  ((text.toLower.splitOn "'").drop 1).any fun part =>
    let token := part.toList.dropWhile (fun c => c == 's' || c == 'b' || c == 'h' || c == 'd')
    let digits := token.dropWhile Char.isWhitespace |>.takeWhile
      (fun c => c.isAlphanum || c == '_' || c == '?')
    digits.any fun c => c == 'x' || c == 'z' || c == '?'

/-- Compute all written signals and those written on every path. The parser
    can otherwise lower an incomplete procedural assignment as a wire.
    Only whole-variable blocking assignments are in this pilot's scope. -/
private partial def writes (stmts : List AST.SVStmt) :
    Except String (List String × List String) := do
  let mut anyPath := []
  let mut allPaths := []
  for stmt in stmts do
    match stmt with
    | .blockAssign (.ident n) _ =>
      anyPath := n :: anyPath
      allPaths := n :: allPaths
    | _ =>
      let branches ← match stmt with
        | .ifElse _ t e => pure [t,e]
        | .caseStmt _ arms fallback => pure (fallback.getD [] :: arms.map Prod.snd)
        | _ => throw "unsupported combinational statement"
      let paths ← branches.mapM writes
      let touched := (paths.flatMap Prod.fst).eraseDups
      anyPath := touched ++ anyPath
      allPaths := (touched.filter fun n => paths.all (·.2.contains n)) ++ allPaths
  return (anyPath.eraseDups, allPaths.eraseDups)

private def lower (text : String) : Except String Sparkle.IR.AST.Module := do
  if hasUnknown text then throw "unsupported X/Z or wildcard literal"
  let src ← Lexer.run (do
    Lexer.ws
    let m ← Tools.SVParser.Parser.parseModule
    Lexer.ws
    if (← Lexer.peekChar).isSome then throw "trailing text after module"
    pure m) (text.replace "@(*)" "@*")
  unless src.name == "TopModule" do throw "expected TopModule"
  for p in src.ports do
    unless !p.name.isEmpty && p.name.all (fun c => c.isAlphanum || c == '_') do
      throw "unsupported port identifier"
    if p.dir == .inout then throw "inout is unsupported"
  for item in src.items do
    match item with
    | .wireDecl .. | .regDecl _ _ none | .signedDecl .. | .paramDecl ..
    | .contAssign .. => pure ()
    | .alwaysBlock [.star] body =>
      let (somePaths, everyPath) ← writes body
      unless somePaths.all (everyPath.contains ·) do
        throw "possible latch from incomplete combinational assignment"
    | _ => throw "unsupported module item for combinational import"
  let m ← Lower.lowerModule src
  unless m.body.all (fun s => match s with | .assign .. => true | _ => false) do
    throw "expected only combinational assignments"
  let inputs := (src.ports.filter (·.dir == .input)).map (·.name)
  let outputs := (src.ports.filter (·.dir == .output)).map (·.name)
  unless !outputs.isEmpty && inputs == m.inputs.map (·.name) && outputs == m.outputs.map (·.name) do
    throw "missing outputs or changed port order"
  let names := inputs ++ outputs
  unless names.eraseDups.length == names.length do throw "duplicate ports"
  pure m

private def emit (m : Sparkle.IR.AST.Module) : CommandElabM String := do
  let wt := widthTable m
  let (_, cones) ← IO.ofExcept (conesOf m)
  let names := m.inputs.map (·.name)
  let mut body := ""
  let mut total := 0
  for (name, expr) in cones do
    let width ← IO.ofExcept (widthOf wt expr)
    unless width > 0 && wt.get? name == some width do
      throwError "unsupported output width coercion at {name}"
    let term ← denote wt expr
    let rhs ← IO.ofExcept (render names term.raw)
    body := if body.isEmpty then rhs else s!"({body} ++ {rhs})"
    total := total + width
  let params := String.join (m.inputs.map fun p => s!" (p_{p.name} : BitVec {p.ty.bitWidth})")
  return s!"def circuit{params} : BitVec {total} := {body}\n"

end DualImport

def main (args : List String) : IO Unit := do
  let [src, dst] := args | throw (IO.userError "expected Design.sv Circuit.lean")
  let m ← IO.ofExcept (DualImport.lower (← IO.FS.readFile src))
  -- Sparkle.denote builds syntax in CommandElabM. An empty environment
  -- suffices here and no source from the model is elaborated as Lean.
  let ctx : Lean.Elab.Command.Context :=
    { fileName := src, fileMap := default, snap? := none, cancelTk? := none }
  let st := mkState (← Lean.mkEmptyEnvironment)
  match ← ((DualImport.emit m).run ctx).run' st |>.toBaseIO with
  | .ok text => IO.FS.writeFile dst text
  | .error err => throw (IO.userError (← err.toMessageData.toString))
