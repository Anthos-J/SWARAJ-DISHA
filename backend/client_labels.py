"""Partner names in client files (decision D2).

Naming a partner lets the client go direct, so client files say "Partner A — neocloud,
Mumbai". ESDS sites are always named. Sites of one partner share a letter.
"""

from __future__ import annotations

from string import ascii_uppercase
from typing import Any, Iterable

BUCKET_LABELS: dict[str, str] = {
    "esds_native": "ESDS",
    "sovereign_ai_factory": "sovereign AI factory",
    "neocloud": "neocloud",
    "hyperscaler": "hyperscaler",
    "turnkey_oem": "hardware supplier",
    "colocation_shell": "colocation",
    "depin_marketplace": "marketplace",
    "consumer_only_cloud": "consumer cloud",
}


COUNTRY_SHORT: dict[str, str] = {
    "United States": "USA",
    "United Kingdom": "UK",
    "United Arab Emirates": "UAE",
}


class PartnerLabels:
    """Assigns labels in the order sites are given, which should be rank order."""

    def __init__(self, sites: Iterable[Any], reveal: bool = False) -> None:
        self.reveal = reveal
        self._letters: dict[str, str] = {}
        for site in sites:
            if site.supply_bucket != "esds_native":
                self._letter(site)

    def _letter(self, site: Any) -> str:
        if site.provider_id not in self._letters:
            self._letters[site.provider_id] = ascii_uppercase[len(self._letters)]
        return self._letters[site.provider_id]

    def is_named(self, site: Any) -> bool:
        return self.reveal or site.supply_bucket == "esds_native"

    def provider(self, site: Any) -> str:
        if self.is_named(site):
            return site.provider_name
        return f"Partner {self._letter(site)}"

    def site(self, site: Any) -> str:
        if self.is_named(site):
            return site.site_name
        place = getattr(site, "city_or_region", None) or site.country
        endings = (site.country, COUNTRY_SHORT.get(site.country, site.country))
        if not any(e in place for e in endings):
            place = f"{place}, {site.country}"
        return f"{BUCKET_LABELS.get(site.supply_bucket, 'provider')}, {place}"

    def full(self, site: Any) -> str:
        if self.is_named(site):
            return site.site_name
        return f"{self.provider(site)} — {self.site(site)}"

    def facility_id(self, site: Any) -> str:
        return site.facility_id if self.is_named(site) else "Withheld"

    def clean(self, text: str, site: Any) -> str:
        """Remove this site's names from a free-text note."""
        if self.is_named(site):
            return text
        for name in (site.site_name, site.provider_name):
            text = text.replace(name, self.provider(site))
        return text
