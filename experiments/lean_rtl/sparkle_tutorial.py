"""Body-only examples adapted from the Verilean Sparkle tutorials (Apache-2.0).

Source revision b50e1bbdd64a9a04795e3b9975c0ee7985616fa5.
We use p_ inputs, decimal literals, explicit widths and packed outputs instead
of records. The counter adds a synchronous reset for the benchmark wrapper.
Examples are fixed across tasks. Only the questions and bodies below are sent.
"""

EXAMPLES = (
    # docs/Tutorial.md L930–940, bit slicing and concatenation.
    ("From the 16-bit p_bus, pack bits [10:3] above bit 1. "
     "The result is 9 bits. The slice arguments are start and length.",
     """let octet := Signal.map (fun x => BitVec.extractLsb' 3 8 x) p_bus
let flag := Signal.map (fun x => BitVec.extractLsb' 1 1 x) p_bus
octet ++ flag"""),

    # docs/tutorial/md/Ch04_Modules.md L150–165, alu4.
    ("For 4-bit p_a and p_b, the 2-bit p_op selects add, subtract, AND, OR "
     "for opcodes 0, 1, 2, 3. Pack the 4-bit result above its 1-bit zero flag.",
     """let result := Signal.mux (p_op === 0#2) (p_a + p_b)
  (Signal.mux (p_op === 1#2) (p_a - p_b)
    (Signal.mux (p_op === 2#2) (p_a &&& p_b) (p_a ||| p_b)))
let zero := Signal.mux (result === 0#4) (Signal.pure 1#1) (Signal.pure 0#1)
result ++ zero"""),

    # docs/Tutorial.md L499–511, macPipe.
    ("Compute p_a * p_b + p_c modulo 16 with two cycles of latency. "
     "All three inputs and the output are 4 bits. Delay the addend with the product.",
     """let ra := Signal.register 0#4 p_a
let rb := Signal.register 0#4 p_b
let rc := Signal.register 0#4 p_c
let product := Signal.register 0#4 (ra * rb)
let addend := Signal.register 0#4 rc
product + addend"""),

    # docs/Tutorial.md L53–57 and L84–94, counter8 and counterAndParity.
    ("On each rising edge, clear an 8-bit counter on p_reset, otherwise increment "
     "on p_en or hold. Both inputs are active-high 1-bit signals. "
     "Pack the count above its odd flag (bit 0).",
     """let count := Signal.loop fun (q : Signal dom (BitVec 8)) =>
  let step := Signal.mux (p_en === 1#1) (q + 1#8) q
  let data := Signal.mux (p_reset === 1#1) (Signal.pure 0#8) step
  Signal.register 0#8 data
let oddBit := Signal.map (fun x => BitVec.extractLsb' 0 1 x) count
count ++ oddBit"""),
)

TUTORIAL = "Worked Sparkle examples. Each answer contains only the function body.\n\n" + "\n\n".join(
    f"Example {i}. {question}\n```lean\n{body}\n```"
    for i, (question, body) in enumerate(EXAMPLES, 1)
) + "\n\nEnd of examples. Answer only the following task with one Lean code block."
