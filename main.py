import uvicorn
from config import PORT, HOST

if __name__ == "__main__":
    print(f"==================================================")
    print(f" CrossPost Studio (Pixiv Ugoira & Multi-Poster) ")
    print(f" URL: http://{HOST}:{PORT}")
    print(f"==================================================")
    uvicorn.run("server:app", host=HOST, port=PORT, reload=False)
