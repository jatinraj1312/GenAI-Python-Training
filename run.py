import os

from onboarding import create_app

app = create_app()

if __name__ == "__main__":
    if os.getenv("APP_ENV") == "production":
        raise SystemExit("Use Gunicorn for production; see README.md.")
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")), debug=False)
