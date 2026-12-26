"""Optional screenshot helper for reference proposal HTML files. Not required to run the pipeline."""
import asyncio
from pathlib import Path
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
REFS = {"1sunset": "1sunset.html", "d1buchu": "d1buchu.html", "sonos": "share-sonos-4zone.html"}


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--no-sandbox"])
        for k, f in REFS.items():
            path = HERE / f
            if not path.exists():
                continue
            for w, h, tag in [(1440, 900, "d"), (390, 844, "m")]:
                pg = await b.new_page(viewport={"width": w, "height": h})
                await pg.goto(path.as_uri())
                await pg.screenshot(path=str(HERE / "shots" / f"{k}-{tag}.png"), full_page=True)
        await b.close()


if __name__ == "__main__":
    asyncio.run(main())
