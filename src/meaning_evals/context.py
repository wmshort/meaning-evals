"""What a command is given: the settings, the paths, the environment, the clock and clients.

`cli` builds one `Context` and passes it to the command's handler, so no handler reads the
environment or the clock for itself.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from meaning_evals.config import Layout, Settings
from meaning_evals.providers import ClientSettings, Provider, ProviderName, read_keys

ProviderFactory = Callable[[ProviderName, str, ClientSettings], Provider]


@dataclass(frozen=True)
class Context:
    settings: Settings
    layout: Layout
    environ: Mapping[str, str]
    provider_factory: ProviderFactory
    now: Callable[[], datetime]

    def providers(self, names: set[ProviderName]) -> dict[ProviderName, Provider]:
        """One client per provider; fails before any call if a key is missing."""
        keys = read_keys(names, self.environ)
        client = self.settings.requests.client_settings()
        return {name: self.provider_factory(name, key, client) for name, key in keys.items()}
