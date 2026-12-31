import os

# The API under test keeps no search index: its lifespan would load one from the
# development database, and a search with its own session must see that session's jobs.
os.environ["INDEX_REFRESH_SECONDS"] = "0"
