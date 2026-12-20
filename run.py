import os

from app import create_app
from scripts.seed_data import seed_all

app = create_app()

# For beginner-friendly local demos, auto-seed sample photographers if local store is empty.
if app.config["APP_ENV"] == "local" and not app.extensions["repos"].photographers.list_photographers():
    seed_all(app, include_sample_data=True)

if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=debug)
