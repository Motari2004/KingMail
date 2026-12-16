from dotenv import load_dotenv
load_dotenv()

from sl_manager.app import app, PORT

if __name__ == "__main__":
    # Development only. In production use:
    #   gunicorn app:app --bind 0.0.0.0:$PORT
    app.run(host="0.0.0.0", port=PORT)
