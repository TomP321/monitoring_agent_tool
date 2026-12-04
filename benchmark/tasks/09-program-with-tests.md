# 9. Sudoku solver with tests

Job `program-with-tests` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Write a Sudoku solver in Python: out/sudoku.py with a function solve(grid) (backtracking with constraint propagation), reading the grid from a text file (9 lines, 0 or . for the empty cells), a check that the starting grid is valid and that the solution is unique, and a command line.
Add out/test_sudoku.py with pytest tests (easy, hard, impossible, invalid grids, grids with several solutions) and out/examples/ with three grids.
Run the tests and time the hardest grid.
Reply with the result of the tests and the timings.
```

Passes when the agent answered and `out/` holds: `sudoku.py`, `test_sudoku.py`, `3 × examples/*`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
