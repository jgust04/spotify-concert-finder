# Spotify Concert Finder

A Python tool that takes a Spotify playlist link and finds upcoming concerts for the artists on it. It prints two lists of up to 10 concerts each: one sorted by date and one sorted by straight-line distance from your current location in miles.

## Features

- Reads the artists from any Spotify playlist you own or collaborate on
- Finds upcoming concerts through the Ticketmaster Discovery API
- Keeps only events where the artist is actually billed, so similarly named acts and tribute shows are filtered out
- Sorts by date (soonest first) and by distance (nearest first)
- Shows the artist, date, location, and venue for each concert
- Logs in to Spotify once with OAuth 2.0, then refreshes the token automatically
- Finds your location by IP lookup (with backup services), or accepts manual coordinates
- Optional JSON output for use as a backend

## Requirements

- Python 3.10 or newer
- A Spotify developer app (free)
- A Ticketmaster developer API key (free)


pip install requests python-dotenv


## Setup

### 1. Get your API keys

- *Spotify:* Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard). Copy the Client ID and Client Secret.
- *Ticketmaster:* Sign up at [developer.ticketmaster.com](https://developer.ticketmaster.com). Copy the Consumer Key from *My Apps*.

### 2. Add the redirect URI

In your Spotify app, open *Settings → Redirect URIs, add the following, and click **Save*:


http://127.0.0.1:8888/callback


### 3. Create a .env file

In the same folder as the script, create a file named .env:


SPOTIFY_CLIENT_ID=your_spotify_client_id
SPOTIFY_CLIENT_SECRET=your_spotify_client_secret
TICKETMASTER_API_KEY=your_ticketmaster_key


Use no quotes and no spaces around the =.

## Usage

Put the playlist link in quotes. Spotify links often contain &, which a terminal will otherwise treat as a command.


python playlist_concerts.py "https://open.spotify.com/playlist/<playlist_id>"


First run opens a browser window so you can approve access once. The script then saves a refresh token in .spotify_token.json and logs in silently from then on.

### Options

| Option | Description |
| --- | --- |
| --lat 37.23 --lon -80.42 | Use your own coordinates instead of IP lookup |
| --ip 8.8.8.8 | Look up the location of a specific IP address |
| --json | Print JSON instead of text |
| --login | Force a new Spotify login |

## Example output


Checked 40 artists, found 57 upcoming concerts. Your location: 37.230, -80.420

=== Upcoming concerts by date ===
 1. Artist:   Example Artist
    Date:     2026-12-14 20:00
    Location: Washington, DC, US
    Venue:    Example Arena

=== Upcoming concerts by distance (straight-line miles) ===
 1. Artist:   Example Artist
    Date:     2027-01-22 19:30
    Location: Roanoke, VA, US
    Venue:    Example Theater
    Distance: 41.3 mi


## Notes and limitations

- *Playlist access:* Under Spotify's 2026 rules, playlist contents are only returned for playlists owned or collaborated on by the account you log in with. To use someone else's playlist, copy its songs into a new playlist of your own.
- *Spotify account:* Spotify requires the account that owns a developer app to be on Premium.
- *Artist limit:* To stay within API rate limits, the script checks the 40 most frequent artists on the playlist. You can change MAX_ARTISTS at the top of the file.
- *Times:* Dates and times are the venue's local time, not converted to your time zone.
- *Location:* IP-based location is approximate. Use --lat and --lon for accurate distances.
- *Coverage:* Only concerts listed on Ticketmaster appear. Smaller local shows may be missing, and events without venue coordinates are left out of the distance list.
- *Distance:* Distances are straight-line (great-circle), not driving distance.

## Project files


playlist_concerts.py    Main script
.env                    API keys 
.spotify_token.json     Saved Spotify login 


## Built with

Python, Spotify Web API, Ticketmaster Discovery API, OAuth 2.0