import json
from fastapi import HTTPException
from langchain.tools import tool
from database import SessionLocal
from schemas import WatchlistAdd
from watchlist_service import add_show_to_watchlist, update_user_show
from tmdb import discover_movies, search_shows
from preference_service import get_user_preferences as fetch_user_preferences
from models import Shows, UserShow
from langchain.tools import ToolRuntime
from sql_agent_context import UserContext

@tool
def search_tmdb_movies(
    genre_id: int | None = None,
    year: int | None = None,
    release_date_gte: str | None = None,
    release_date_lte: str | None = None,
    vote_average_gte: float | None = None,
    vote_count_gte: int = 100,
    sort_by: str = "vote_average.desc",
    original_language: str | None = None,
    exclude_collected: bool = False,
    runtime: ToolRuntime[UserContext] = None,
) -> list[dict]:
    """
    Discover movies using TMDB (The Movie Database), an external
    catalog of movies containing genres, release dates, ratings,
    popularity information, and movie descriptions.

    Use this tool to:
    - Discover movies based on user-specified criteria.
    - Find candidates for personalized recommendations.
    - Explore movies across different genres and time periods.
    - Combine multiple filters for more targeted searches.

    AVAILABLE FILTERS:
    - genre_id: TMDB genre ID. Optional.
    - year: Filter by primary release year.
    - release_date_gte: Earliest release date (YYYY-MM-DD).
    - release_date_lte: Latest release date (YYYY-MM-DD).
    - vote_average_gte: Minimum TMDB rating (0-10).
    - vote_count_gte: Minimum number of user votes.
    - sort_by: Determines the order of search results.
    - original_language: Original language code (e.g. en, fr).
    - exclude_collected: Set to True for personalized
      recommendations to exclude movies already in the
      authenticated user's collection.
      Keep False for general movie discovery.

    COMMON GENRE IDS:
    Action=28, Adventure=12, Animation=16, Comedy=35,
    Crime=80, Documentary=99, Drama=18, Family=10751,
    Fantasy=14, History=36, Horror=27, Music=10402,
    Mystery=9648, Romance=10749, Science Fiction=878,
    Thriller=53, War=10752, Western=37.

    SORTING OPTIONS:
    - vote_average.desc: Highest-rated movies first.
    - popularity.desc: Most popular movies first.
    - primary_release_date.desc: Most recent releases first.
    - revenue.desc: Highest-grossing movies first.

    SEARCH GUIDELINES:
    - Choose filters based on the user's actual request.
    - Do not apply unnecessary release date restrictions.
    - For personalized recommendations, consider highly
      rated movies with a meaningful number of votes.
    - Do not assume popularity means personal compatibility.
    - Use vote_average.desc when searching for highly rated
      movies, unless another sorting method is more relevant.
    - Use popularity.desc when the user requests popular or
      trending movies.
    - Use primary_release_date.desc when the user requests
      recent releases.
    - Combine genre, year, and rating filters when useful.
    - All filters are optional and can be combined.

    LIMITATIONS:
    - Returns up to 20 movies per search.
    - Results depend on TMDB's available data.
    - TMDB ratings reflect general audience opinions,
      not the ReelMatch user's personal ratings.
    - This tool does not search actors, directors, or awards.
    """
    movies = discover_movies(
        genre_id=genre_id,
        year=year,
        release_date_gte=release_date_gte,
        release_date_lte=release_date_lte,
        vote_average_gte=vote_average_gte,
        vote_count_gte=vote_count_gte,
        sort_by=sort_by,
        original_language=original_language
    )

    if not exclude_collected:
        return movies

    user_id = runtime.context.user_id

    db = SessionLocal()

    try:
        preferences = fetch_user_preferences(user_id, db)
    finally:
        db.close()

    excluded_ids = set(preferences.get("excluded_tmdb_ids", []))

    return [
        movie for movie in movies
        if movie["tmdb_id"] not in excluded_ids
    ]


@tool
def add_to_watchlist(
    tmdb_id: int,
    runtime: ToolRuntime[UserContext]
) -> str:
    """
    Add a movie to the user's watchlist.

    Use this tool only when the user explicitly asks
    to add a movie or confirms a previous suggestion.

    The movie must be identified by its TMDB ID.
    """
    user_id = runtime.context.user_id
    db = SessionLocal()
    try:
        show_data = WatchlistAdd(
            tmdb_id=tmdb_id,
            media_type="movie"
        )
        result = add_show_to_watchlist(
            user_id=user_id,
            show_data=show_data,
            db=db
        )
        return json.dumps(result)
    except HTTPException as e:
        db.rollback()
        return json.dumps({
            "status": "error",
            "status_code": e.status_code,
            "message": e.detail
        })
    finally:
        db.close()


@tool
def get_user_preferences(
    runtime: ToolRuntime[UserContext]
) -> dict:
    """
    Retrieve the authenticated user's recommendation
    preferences and excluded TMDB IDs.
    """
    user_id = runtime.context.user_id

    db = SessionLocal()
    try:
        return fetch_user_preferences(user_id, db)
    finally:
        db.close()


@tool
def mark_movie_as_watched(
        tmdb_id: int,
        runtime: ToolRuntime[UserContext],
        rating: int | None = None
)->dict:
    """
        Mark an existing movie in the user's collection as watched.

        Optionally assign a rating between 1 and 10.
        Preserve the existing rating if no new rating is provided.

        Use this tool instead of SQL queries when the user
        explicitly requests to mark a movie as watched.
        """
    user_id = runtime.context.user_id
    db = SessionLocal()

    try:
        user_show = (
            db.query(UserShow)
            .join(Shows, UserShow.show_id == Shows.id)
            .filter(
                UserShow.user_id == user_id,
                Shows.tmdb_id == tmdb_id,
                Shows.media_type == "movie"
            )
            .first()
        )
        if user_show is None:
            raise HTTPException(status_code=404, detail="User show not found")
        result = update_user_show(
            user_id=user_id,
            user_show_id=user_show.id,
            db=db,
            rating=rating
        )
        return result
    except HTTPException as e:
        db.rollback()
        return {
            "status": "error",
            "status_code": e.status_code,
            "message": e.detail
        }

    finally:
        db.close()


@tool
def search_movie_by_title(
    title: str,
    year: int | None = None
) -> list[dict]:
    """
    Search for movies by title and optionally release year.

    Use this tool to resolve a movie's TMDB ID before
    performing watchlist operations.

    Never guess or invent TMDB IDs.

    If multiple plausible matches exist, ask the user
    to clarify which movie they mean.
    """

    results = search_shows(title)
    matches = []
    for show in results:
        if show["media_type"] != "movie":
            continue

        if year is not None:
            release_date = show.get("release_date")

            if not release_date:
                continue

            if release_date[:4] != str(year):
                continue

        matches.append(show)

    return matches
