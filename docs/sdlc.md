# Software development lifecycle

How `plat` is planned, built, verified and released. The point of writing it
down is that the process is checkable: every claim here corresponds to
something a reader can run or inspect.

## 1. Branching model

| Branch | Purpose | Protection |
|---|---|---|
| `main` | Always releasable. Every commit passes CI. | PR required, CI green |
| `feature/<topic>` | Development of one change | — |
| `fix/<topic>` | Defect repair with a failing test first | — |

Trunk-based: short-lived branches, small merges, no long-running divergence.

## 2. Definition of ready

A change may start when the problem statement names:

- the quantity being computed and its units,
- the acceptance criterion (what result would count as correct),
- the reference it will be validated against.

## 3. Definition of done

- [ ] Tests added, failing before the change and passing after
- [ ] Lint and format gates pass
- [ ] Public API documented with units and failure modes
- [ ] CHANGELOG updated
- [ ] UAT scenario added or updated when user-visible behavior changes
- [ ] Performance characteristics stated if the change touches a hot path

## 4. Verification layers

| Layer | Question it answers | Where |
|---|---|---|
| Unit | Does this function compute what it claims? | `tests/` |
| Property | Does it hold invariants over many inputs? | `tests/` |
| Cross-implementation | Do the fast path and the reference agree? | `tests/` |
| Acceptance (UAT) | Can a user achieve the documented outcome? | [docs/uat.md](uat.md) |
| Performance | Is the hot path still fast? | `benchmarks/` |

Run everything:

```bash
pytest -q
```

## 5. Release process

1. Update `CHANGELOG.md`, moving *Unreleased* items under the new version.
2. Bump `version` in `pyproject.toml` (semantic versioning).
3. Tag: `git tag -a vX.Y.Z -m "vX.Y.Z"` and push the tag.
4. The tag is the artifact. `main` at that commit is what the documentation
   describes.

### Versioning policy

- **Patch** — defect repair, no API change, no numerical change beyond
  floating-point noise.
- **Minor** — additive API, new backends or models, performance work.
- **Major** — any change that could alter a previously correct result, any
  removal, any default that changes a number a user already relies on.

A change to a default that alters results is **major**, even if the new
default is better. Silent numerical drift is the failure mode this policy
exists to prevent.

## 6. Dependency policy

Runtime dependencies are declared explicitly, including those that would
otherwise resolve transitively. Optional accelerators are extras, never
required, and the library must import and pass its tests without any of them.

## 7. Security and data

No credentials in the repository, no customer or operational data, no outputs
regenerable from code. Data caches, model artifacts and rendered reports are
ignored by `.gitignore` by design.
