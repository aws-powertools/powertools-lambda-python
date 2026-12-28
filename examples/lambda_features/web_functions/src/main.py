from aws_lambda_powertools.event_handler import HttpResolver

app = HttpResolver()  # (1)!


@app.get("/hello")
def hello():
    return {"message": "Hello from Lambda Web Functions"}


@app.get("/hello/<name>")
def hello_name(name: str):
    return {"message": f"Hello {name}"}
