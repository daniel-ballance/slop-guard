/-
  Opt-in Lean 4 mathematical proofs corresponding to `src/refsvc/domain/orders.py`.
  Keep synchronized via `verification/manifest.json` (`check_sync.py`).
-/

def maxBps : Nat := 10000

def applyDiscount (amountCents discountBps : Nat) : Nat :=
  amountCents - (amountCents * discountBps) / maxBps

def computeTotal (subtotalCents discountBps taxBps : Nat) : Nat :=
  let discounted := applyDiscount subtotalCents discountBps
  discounted + (discounted * taxBps) / maxBps

theorem applyDiscount_le_amount (amount discountBps : Nat) :
    applyDiscount amount discountBps ≤ amount := by
  exact Nat.sub_le amount ((amount * discountBps) / maxBps)

theorem applyDiscount_full_zero (amount : Nat) :
    applyDiscount amount maxBps = 0 := by
  unfold applyDiscount maxBps
  have h : (amount * 10000) / 10000 = amount := Nat.mul_div_cancel amount (by decide)
  rw [h]
  exact Nat.sub_self amount

theorem applyDiscount_antitone (amount d1 d2 : Nat) (h : d1 ≤ d2) :
    applyDiscount amount d2 ≤ applyDiscount amount d1 := by
  unfold applyDiscount
  have hmul : amount * d1 ≤ amount * d2 := Nat.mul_le_mul_left amount h
  have hdiv : (amount * d1) / maxBps ≤ (amount * d2) / maxBps :=
    Nat.div_le_div_right hmul
  exact Nat.sub_le_sub_left hdiv amount
