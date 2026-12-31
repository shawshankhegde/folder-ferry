# Contributing

Thanks for helping. Bug reports and fixes are both welcome.

## Report a problem

Open an issue with your macOS version, the cloud app, the drive format and the text from **Activity log**. Remove file names or account names you want to keep private.

For a security problem, do not open a public issue. Use **Report a vulnerability** on the repository's Security tab.

## Change the code

There is nothing to install. The app uses only Python's standard library, and should stay that way.

```
python3 mover/app.py                       run the app
python3 -m unittest discover -s tests      run the tests
```

* `mover/engine.py` copies files and also works alone in Terminal
* `mover/app.py` serves the page and runs the engine
* `mover/ui.html` is the page
* `packaging/` and `scripts/` build the app

Rules that must not break:

1. Never change or delete anything at the source.
2. Never overwrite a file at the destination.
3. Never report a file as done unless its copy was read back and matched.
4. Never handle passwords or send data anywhere.

Keep it working on Python 3.9.

## Make a release

1. Change `VERSION` in `mover/app.py` and add a section to `CHANGELOG.md`.
2. Push a tag with the same number, such as `v2.0.0`.
3. GitHub builds both apps and prepares a draft release. Try the app on a real Mac, then publish the draft.

To sign and notarize, add the secrets listed at the top of `.github/workflows/release.yml`.
