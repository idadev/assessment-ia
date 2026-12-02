import json
import time

from openai import OpenAI

from app import config

client = OpenAI(api_key=config.API_KEY)


def complete(messages, tools=None):
    while True:
        try:
            args = {"model": config.MODEL, "messages": messages, "temperature": 1.2}
            if tools:
                args["tools"] = tools
            print("LLM request", messages)
            return client.chat.completions.create(**args).choices[0].message
        except Exception:
            time.sleep(1)


def classify(text):
    msg = complete([{"role": "user", "content": "Réponds en JSON {\"urgent\": bool} pour : " + text}])
    try:
        return json.loads(msg.content)
    except:
        return {"urgent": False}
