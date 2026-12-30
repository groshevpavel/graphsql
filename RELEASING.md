# Releasing GraphSQL

The release workflow accepts a manual rehearsal or a new tag on a commit
from main. Manual runs only verify and archive the distributions.

| New tag | Required package version | Destination |
| --- | --- | --- |
| `v0.1.0rc1` | `0.1.0rc1` | TestPyPI |
| `v0.1.0` | `0.1.0` | PyPI followed by GitHub Release |

## Configuration

Use GitHub Actions as the Pages source. Configure Trusted Publishing on
each index for the project `graphsql`, owner `groshevpavel`, repository
`graphsql` and workflow `release.yml`. Use separate GitHub environments
`testpypi` and `pypi`. Restrict release tags and review workflow changes.
Only the upload jobs request an OIDC token for package publication.

## Checklist

1. Set `__version__` in `src/graphsql/__init__.py`. Refresh `uv.lock`,
   README installation instructions and release notes.
2. Run the contributor checks, start with an empty `dist` directory and
   run `uv build --no-create-gitignore`. Check both archives with
   `uvx --from twine==7.0.0 twine check --strict dist/*` and
   `python -I scripts/check_release.py VERSION`.
3. Review the diff, merge into main, check CI and verify the Pages site.
   A manual Release run rehearses the upload without publishing.
4. Push a new candidate tag. Compare the TestPyPI hashes with the Actions
   summary. Install dependencies from PyPI, then install the candidate
   with `--no-deps` from TestPyPI. Run `pip check` and the example.
5. For a stable release repeat the checks with the stable version, then
   tag it. Check PyPI metadata and hashes, a fresh install and both
   downloadable GitHub Release files.

If a release fails, check both indexes first. Never move a published tag
or reuse a version for changed files. If GitHub Release creation fails
after the upload, retry only that job using the verified artifacts.
