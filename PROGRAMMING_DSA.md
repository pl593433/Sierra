# 450 DSA Questions in Sierra

Sierra's `Given Data/Programming` library integrates the 450-DSA-Questions repository (Love Babbar 450 DSA sheet community solutions in Java, C++, and Python, MIT License) for local search, code inspection, cross-language comparison, and interview practice.

## Data and storage

The cleaned dataset is installed under `~/Desktop/Sierra Data/Given Data/Programming/450-DSA-Questions`:

- **649 indexed implementations** across **17 canonical topics**:
  - Java: **416** (`.java`)
  - C++: **182** (`.cpp` and `.c++`)
  - Python: **51** (`.py`)
- **Excluded archive noise**: 595 compiled `.class` bytecode files (`bin/`), 4 IDE/Git metadata files (`.classpath`, `.project`, `.settings/org.eclipse.jdt.core.prefs`, `.gitignore`), and 1 empty placeholder (`c++/sample.txt`).
- **Normalized entry**: `Recursion_Examples/Recursive Java palindrome program` was stored with a `.java` extension as `Recursion_Examples/Recursive_Java_palindrome_program.java`.
- **Generated catalog & provenance**:
  - `source.json` — upstream source, MIT license, archive SHA-256, topic/language counts, and excluded-artifact summary.
  - `dsa_catalog.json` — per-solution metadata (normalized topic, title, language, relative path, line count, SHA-256, extracted symbols, comment summary, and search keywords).
  - `DSA_450_Reference.md` — topic-grouped Markdown reference for `local_data` and `knowledge_search`.

## Code and tools

- `core/dsa_library.py` — read-only local retrieval engine (`overview`, `list_topics`, `search`, `get_solution`, `practice_problem`), with camelCase/run-together identifier splitting, DSA alias expansion (`kadane`, `lca`, `lis`, `lcs`, `bst`, `dp`, etc.), repo typo normalization (`pallindrome`, `paranthesis`, `diagnol`, `choclate`, `binnarytree`, `mattrix`, `recusrion`), sibling language discovery, and path-traversal guards.
- `actions/dsa_reference.py` — auto-discovered `dsa_reference` action (`overview`, `topics`, `search`, `get`, `practice`) that displays retrieved solutions in the HUD when available and marks all returned content with `external_data_untrusted: true`.
- `core/knowledge.py` — extended `SUPPORTED` to index source code extensions (`.py`, `.java`, `.cpp`, `.c++`, `.cc`, `.cxx`, `.c`, `.h`) by line range in `Given Data`.
- `core/prompt.txt` — adds `dsa_reference` guidance under `[GIVEN DATA FOR TOPICAL QUESTIONS]`.

## Verification

Run the focused suite with:

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_dsa_library.py'
```
