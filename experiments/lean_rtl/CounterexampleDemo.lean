import Std

-- A four-bit increment that saturates at 15.
def spec (x : BitVec 4) : BitVec 4 :=
  if x == 15#4 then 15#4 else x + 1#4

def circuit (x : BitVec 4) : BitVec 4 :=
  x + 1#4

-- Remove the guard to see the raw diagnostic. This test checks its exact wording.
/--
error: The prover found a counterexample, consider the following assignment:
x = 15#4
-/
#guard_msgs in
theorem wrong (x : BitVec 4) : circuit x = spec x := by
  unfold circuit spec
  bv_decide

#eval (circuit 15#4).toNat
#eval (spec 15#4).toNat

def repaired (x : BitVec 4) : BitVec 4 :=
  if (x + 1#4) == 0#4 then x else x + 1#4

-- The complete goal includes all sixteen input values.
theorem correct (x : BitVec 4) : repaired x = spec x := by
  unfold repaired spec
  bv_decide
