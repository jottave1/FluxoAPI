import os
os.environ.setdefault('APPLICATION_NAME','FluxoAPI')
from identity import app

if __name__=='__main__':
    import uvicorn
    uvicorn.run('server:app',host=os.getenv('HOST','127.0.0.1'),port=int(os.getenv('PORT','8106')))
