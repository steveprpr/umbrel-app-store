# Stephen's Umbrel Community App Store

Add this repository's URL in umbrelOS: App Store → ⋯ → Community App Stores.

## Apps

- **Sonarr / Radarr / Prowlarr** (`stephen-sonarr`, `stephen-radarr`, `stephen-prowlarr`): the official Umbrel images, repackaged without the Transmission dependency and Umbrel's media-app-configurator, so qBittorrent VPN is the only download client.
- **qBittorrent VPN** (`stephen-qbittorrent-vpn`): qBittorrent inside Gluetun's network namespace, tunnelled through Private Internet Access (OpenVPN, port forwarding, CA Montreal/Toronto). Gluetun's firewall is the kill switch; extra iptables rules block new connections from the tunnel namespace to private address ranges.

- **Media Archiver** (`stephen-media-archiver`): nightly job that moves idle movies and ended series from the internal drive to the WD USB archive via Radarr/Sonarr, fetches subtitles first (Bazarr) and restores Jellyfin watch status. Ships in dry-run mode (`DRY_RUN=true` in its compose). Reads API keys read-only from the apps' own configs; the Jellyfin key is the one named `media-archiver`. Tag a title `keep` to exclude it.
- **HA iPad Panel** (`stephen-ha-panel`, port 8199): pages for the iPad mini 2 (Safari 12). `/` is a touch control page for Mia's room (Mia Sun bulbs, sunrise/sunset switches and times, sounds and music via Google Assistant, volume capped at 25%); `/energy` shows the Home Assistant `ipad-energy` dashboard as a PNG rendered every minute. No Umbrel sign-in; the API only accepts Mia's room actions and the HA token stays on the server at `app-data/stephen-ha-panel/data/ha_token` (non-admin HA user).
- **TV Discover** (`stephen-tv-discover`, port 8790, friendly name http://tv/): discovery page on top of Seerr: trending and new shows, a Movies tab (new releases first, movie requests), filters (genre, streaming service, network, years, rating, status), "describe what you like" free-text search, recommendations from the library, library/requested badges and one-click requests (latest season, all seasons or season 1). Reads Seerr's API key from its settings. Optional AI for the describe box: an OpenRouter key saved on the server at `app-data/stephen-tv-discover/data/ai_api_key`.

No secrets live in this repository. PIA credentials are files created on the server outside app-data at `/home/umbrel/umbrel/secrets/pia/` (`openvpn_user`, `openvpn_password`, root-owned, mode 600).
