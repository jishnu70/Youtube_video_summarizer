from functools import lru_cache
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

from worker.config import get_settings


class Summarizer:
    MAX_SINGLE_PASS_WORDS = 100_000
    CHUNK_WORDS = 50_000
    RETRYABLE_MARKERS = (
        "404",
        "429",
        "503",
        "504",
        "NOT_FOUND",
        "UNAVAILABLE",
        "DEADLINE_EXCEEDED",
    )

    def __init__(
        self,
        api_key: str | None = None,
        model_name: str | None = None,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key or settings.GEMINI_API_KEY
        self.model_name = model_name or settings.GEMINI_MODEL
        self.models_to_try = list(
            dict.fromkeys([self.model_name, *settings.GEMINI_FALLBACK_MODELS])
        )
        self.llm = ChatGoogleGenerativeAI(
            model=self.model_name,
            google_api_key=self.api_key,
            temperature=0.1,
            timeout=60,
            max_retries=1,
            thinking_budget=0,
        )
        self.prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    (
                        "You are a factual transcript summarizer. Use only facts "
                        "explicitly stated in the transcript. Do not invent, infer, "
                        "or add details. Do not mention YouTube, social media, "
                        "websites, emails, or external platforms. Exclude calls to "
                        "action such as subscribing, sharing, liking, or contacting "
                        "someone. Output only a concise, faithful summary with no "
                        "preamble or commentary."
                    ),
                ),
                ("human", "Transcript:\n{transcript}"),
            ]
        )

    @staticmethod
    def _content_to_text(content: Any) -> str:
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, str):
                    parts.append(block)
                elif isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            return "".join(parts).strip()
        return ""

    def _build_llm(self, model_name: str) -> ChatGoogleGenerativeAI:
        return ChatGoogleGenerativeAI(
            model=model_name,
            google_api_key=self.api_key,
            temperature=0.1,
            timeout=60,
            max_retries=1,
            thinking_budget=0,
        )

    async def _generate(self, transcript: str) -> str:
        messages = self.prompt.format_messages(transcript=transcript)
        last_exc: Exception | None = None
        for model_name in self.models_to_try:
            try:
                llm = (
                    self.llm
                    if model_name == self.model_name
                    else self._build_llm(model_name=model_name)
                )
                response = await llm.ainvoke(messages)
                result = self._content_to_text(response.content)
                if result:
                    return result
            except Exception as exc:
                last_exc = exc
                err_str = str(exc)
                if any(marker in err_str for marker in self.RETRYABLE_MARKERS):
                    continue
                raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Gemini returned an empty summary")

    async def summarize(self, transcript: str) -> str:
        if not transcript.strip():
            raise ValueError("Cannot summarize an empty transcript")

        words = transcript.split()
        if len(words) <= self.MAX_SINGLE_PASS_WORDS:
            return await self._generate(transcript)

        chunks = [
            " ".join(words[index : index + self.CHUNK_WORDS])
            for index in range(0, len(words), self.CHUNK_WORDS)
        ]
        chunk_summaries = [await self._generate(chunk) for chunk in chunks]
        return await self._generate("\n\n".join(chunk_summaries))


@lru_cache(maxsize=1)
def get_summarizer() -> Summarizer:
    return Summarizer()
