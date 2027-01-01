"""The game list, used by wagers and game night. Edit freely.

Each group is a tag in the wagers forum and a choice on the button. Discord's menus limit game night to
50 games in total.
"""
GENRES = {  # kind of game (a forum tag): its games
    "💸・Shooters": [
        "Siege X", "CS2", "MW4", "Valorant", "Overwatch 2", "Black Ops 7",
        "Battlefield 6", "Marvel Rivals", "The Finals", "Halo Infinite",
        "Team Fortress 2", "Bodycam", "Delta Force"],
    "💸・Battle Royale": [
        "Fortnite", "Warzone", "Apex Legends", "PUBG"],
    "💸・Sports": [
        "Rocket League", "EA Sports FC", "Madden NFL", "NBA 2K",
        "College Football", "MLB The Show", "F1", "Forza Horizon",
        "Mario Kart World"],
    "💸・Fighting": [
        "Street Fighter 6", "Tekken 8", "Mortal Kombat 1",
        "Smash Bros. Ultimate", "Brawlhalla", "UFC"],
    "💸・Strategy": [
        "League of Legends", "Dota 2", "Clash Royale", "Teamfight Tactics",
        "Chess"],
    "💸・Party": [
        "Minecraft", "Roblox", "Rust", "GTA", "Fall Guys",
        "Dead by Daylight", "Golf With Your Friends"],
}
WAGER_GAMES = [game for games in GENRES.values() for game in games]
# co-op and hangout picks: game night only
NIGHT_GAMES = WAGER_GAMES + [
    "Among Us", "Lethal Company", "R.E.P.O.", "Peak",
    "Surprise me", "Just hanging out"]
