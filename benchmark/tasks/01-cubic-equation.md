# 1. Cubic equation

Job `cubic-equation` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Solve the cubic equation x³ − 3x + 1 = 0. Find all its roots in exact form (explain why Cardano's formula goes through complex numbers here and how the trigonometric form comes out of it) and numerically with at least 10 digits, and verify them by substituting them into the equation.
Put in out/: solution.md with the full working and the verification, and plot.png with the graph of the function and the roots marked.
Reply with the three roots as decimal numbers and a two-line summary.
```

Passes when the agent answered and `out/` holds: `solution.md`, `plot.png`.

The answer is also checked: the three roots 1.5320888862, 0.3472963553, -1.8793852416.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
