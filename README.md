## Setup

1. Clone the repository and install dependencies:
   ```bash
   git clone https://github.com/khanhpham205/KhashHomeTest.git
   cd KhashHomeTest
   pip install -r requirements.txt
   ```

2. Configure environment variables (copy from `.env.sample` if available, never commit your real key):
   ```bash
   export OPENAI_API_KEY="Your-OpenAi-API-key"
   ```

## How to Run Locally

**With Python:**
```bash
python3 main.py
```

**With Docker:**
```bash
docker build -t docs-vector-sync .

docker run --rm \
  -e OPENAI_API_KEY="Your-OpenAi-API-key" \
  -v "$(pwd)/articles:/app/articles" \
  docs-vector-sync
```

## Daily Job Logs

- [Daily Sync Job Logs](https://github.com/khashPham/KhashHomeTest/actions)

## Assistant Screenshot

![Assistant answering a sample question](./Screenshot%20From%202026-12-23%2016-28-14.png)
