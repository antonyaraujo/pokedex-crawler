import asyncio
import logging
import re
import unicodedata
from pathlib import Path

import aiohttp

from parser import OUTPUT_DIR, download_image
from pokeTypes import Ability, BaseStats, Evolution, Pokemon

API_ROOT = "https://pokeapi.co/api/v2"
logger = logging.getLogger(__name__)


def species_slug(name: str) -> str:
    name = name.lower().replace("♀", "-f").replace("♂", "-m")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", name.replace("'", "").replace(".", "")).strip("-")


async def _get_json(session: aiohttp.ClientSession, url: str) -> dict:
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as response:
        response.raise_for_status()
        return await response.json()


def _next_species(node: dict, slug: str) -> list[str] | None:
    if node["species"]["name"] == slug:
        return [child["species"]["name"] for child in node["evolves_to"]]
    for child in node["evolves_to"]:
        result = _next_species(child, slug)
        if result is not None:
            return result
    return None


async def fetch_pokemon(name: str, session: aiohttp.ClientSession) -> Pokemon:
    species = await _get_json(session, f"{API_ROOT}/pokemon-species/{species_slug(name)}/")
    default_form = next(item["pokemon"] for item in species["varieties"] if item["is_default"])
    details = await _get_json(session, default_form["url"])

    catalog = Path(__file__).with_name("pokemons.txt").read_text(encoding="utf-8")
    display_names = {species_slug(line): line for line in catalog.splitlines() if line}
    previous = species["evolves_from_species"]
    next_slugs = []
    if species["evolution_chain"]:
        chain = await _get_json(session, species["evolution_chain"]["url"])
        next_slugs = _next_species(chain["chain"], species["name"]) or []

    stats = {item["stat"]["name"]: item["base_stat"] for item in details["stats"]}
    pokemon = Pokemon(
        name=next(item["name"] for item in species["names"] if item["language"]["name"] == "en"),
        national_number=species["id"],
        category=next(
            (item["genus"] for item in species["genera"] if item["language"]["name"] == "en"),
            "Unknown",
        ),
        types=[item["type"]["name"].title() for item in details["types"]],
        stats=BaseStats(
            hp=stats["hp"],
            attack=stats["attack"],
            defense=stats["defense"],
            sp_atk=stats["special-attack"],
            sp_def=stats["special-defense"],
            speed=stats["speed"],
        ),
        evolution=Evolution(
            previous=display_names.get(previous["name"], previous["name"].title()) if previous else None,
            next=[display_names.get(slug, slug.title()) for slug in next_slugs],
        ),
        abilities=[
            Ability(
                name=item["ability"]["name"].replace("-", " ").title(),
                category="Hidden Ability" if item["is_hidden"] else "",
            )
            for item in details["abilities"]
        ],
    )

    sprites = details["sprites"]
    artwork = sprites.get("other", {}).get("official-artwork", {}).get("front_default")
    image_url = artwork or sprites.get("front_default")
    if image_url:
        destination = OUTPUT_DIR / f"{species['name']}.png"
        try:
            await download_image(session, image_url, destination)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            logger.warning("Could not save PokéAPI image for %s: %s", pokemon.name, exc)
        else:
            pokemon.image_path = destination.as_posix()
    return pokemon
