# Eindhoven rentals

Daily tracker of rental listings in Eindhoven (studio / 1-bed, up to €1,400 incl. utilities).

- Page: GitHub Pages, served from `docs/`
- Collector: `python -m scraper.run [source ...]`, run by `.github/workflows/update.yml` at 06:00 and 16:00 Amsterdam time
- Each source reports a health status; a source that errors or suddenly drops shows a warning on the page, and its listings are kept (marked stale) instead of disappearing.
- `debug/` holds the last raw page per source, for fixing parsers.
