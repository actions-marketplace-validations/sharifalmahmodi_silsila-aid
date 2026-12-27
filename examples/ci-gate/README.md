# CI sibling-safety gate fixture

`pairs.json` is a hand-built labelled fixture (disclosed, not field data):
12 duplicate pairs (same person, registry variants), 12 sibling pairs
(brothers/sisters sharing the patronymic tail), 12 distinct pairs.

```bash
silsila gate --pairs examples/ci-gate/pairs.json \
  --baseline examples/ci-gate/baseline.json \
  --candidate examples/ci-gate/passing.json    # exit 0
silsila gate --pairs examples/ci-gate/pairs.json \
  --baseline examples/ci-gate/baseline.json \
  --candidate examples/ci-gate/regressed.json  # exit 1: sibling
                                               # inhibition disabled,
                                               # sibling flag rate
                                               # 8.3% -> 91.7%
```

Or use the composite action in your workflow (`uses: sharifalmahmodi/silsila-aid@main`
with `pairs`, `baseline`, `candidate` inputs). Thresholds are yours to set;
passing this fixture does not prove field accuracy on a real registry.
