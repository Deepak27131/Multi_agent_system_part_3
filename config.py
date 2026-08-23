import os
from dotenv import load_dotenv
from langchain_mistralai import ChatMistralAI

load_dotenv()

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
AVIATION_STACK_API_KEY = os.getenv("AVIATION_STACK_API_KEY")
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY")
DATABASE_URL = os.getenv("DATABASE_URL")
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY")


def get_llm():
    return ChatMistralAI(
        model="mistral-small-2506",
        temperature=0,
    )