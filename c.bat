python -m pytest
git add -A
git commit -m "Fix long-word clipping, validate sheet sizes, add settings diagnostics (1.0.1)"
git push
git tag v1.0.1
git push origin v1.0.1