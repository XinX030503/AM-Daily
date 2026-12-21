# Apple Music Daily DJ · Playlist Rotation

A credential-free template extracted from the private Daily DJ pipeline. It plans a fresh playlist, archives the original tracks, verifies the new tracks before removing the old ones, and learns from listener feedback.

**Live Apple integration requires an adapter supplied by the deployer.** This package includes the recommendation and recovery pipeline, an offline demo, a configuration helper and the GitHub Actions workflow. It ships without a MusicKit SDK, a browser session, Apple credentials or a preconfigured account.

## Start here

```sh
git clone --branch rotation --single-branch https://github.com/XinX030503/apple-music-daily-dj-template.git apple-music-daily-dj
cd apple-music-daily-dj
python -m pip install -r requirements.txt
python scripts/demo.py
python -m unittest discover -s tests
```

- [新手部署指南](GUIDE.zh-CN.md)
- [Apple adapter contract](APPLE-ADAPTER.md)
- [Open-source acknowledgements](ACKNOWLEDGEMENTS.md)

Live configuration belongs in an ignored local `.env` or in **GitHub → Settings → Secrets and variables → Actions** on your own private repository. Run `python scripts/configure.py` to create a local `.env` and enter your non-secret settings. The helper leaves keys blank and never uploads anything. The bundled `state.json` is empty. Keep the populated state and its Git history private.
