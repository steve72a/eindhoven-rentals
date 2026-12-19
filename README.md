# Eindhoven rentals

Daily tracker of rental listings in Eindhoven (studio / 1-bed, up to €1,400 incl. utilities).

- Page: GitHub Pages, served from `docs/`
- Collector: `python -m scraper.run [source ...]`, run by `.github/workflows/update.yml` at 06:00 and 16:00 Amsterdam time
- Each source reports a health status; a source that errors or suddenly drops shows a warning on the page, and its listings are kept (marked stale) instead of disappearing.
- `debug/` holds the last raw page per source, for fixing parsers. It is not committed; download it from the "debug-pages" artifact of a workflow run.

## Shared marks (Potential / Contacted / Not interested)

Marks live in `docs/marks.json`, so everyone with the page link sees them read-only.
To change them, click **Edit marks** at the top of the page and paste a GitHub fine-grained token
(Settings → Developer settings → Fine-grained tokens; repository access: only `eindhoven-rentals`;
permission: Contents read and write). The token stays in that browser's local storage only; it is never
in the page or the repo. Each change is saved as a small commit to `docs/marks.json`.
