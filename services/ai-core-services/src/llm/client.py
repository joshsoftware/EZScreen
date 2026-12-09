import asyncio

import httpx
from typing import Optional, Dict, Any, List, Union
from src.core.config import settings
from src.core.logger import logger
from src.llm.schemas import (
    LLMGenerateRequest,
    LLMGenerateResponse,
    LLMChatMessage,
    LLMChatRequest,
    LLMChatResponse,
)


# Groq answers 429 when the key's per-minute token budget is used up (the free
# tier allows 8,000 tokens a minute, less than two question-generation calls).
# The budget refills within seconds, so wait as long as Groq says and retry.
RATE_LIMIT_RETRIES = 5
RATE_LIMIT_MAX_WAIT_SECONDS = 30.0


def _rate_limit_wait_seconds(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retrying a 429: Groq's retry-after, else backoff."""
    header = response.headers.get("retry-after")
    try:
        wait = float(header) if header else 2.0 ** (attempt + 1)
    except ValueError:
        wait = 2.0 ** (attempt + 1)
    return min(max(wait, 1.0), RATE_LIMIT_MAX_WAIT_SECONDS)


class OllamaClient:
    def __init__(self):
        self.url = settings.ollama_url.rstrip("/")
        self.default_model = settings.ollama_model
        self.api_key = settings.ollama_api_key

    def _get_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.2,
        stream: bool = False,
        timeout: float = 90.0,
    ) -> LLMGenerateResponse:
        endpoint_url = f"{self.url}/api/generate"
        payload: Dict[str, Any] = {
            "model": self.default_model,
            "prompt": prompt,
            "stream": stream,
            "options": {"temperature": temperature},
        }
        if system:
            payload["system"] = system

        logger.info(
            "Sending prompt to Ollama Cloud",
            extra={"model": self.default_model, "endpoint": endpoint_url, "temperature": temperature}
        )

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(endpoint_url, json=payload, headers=self._get_headers())
                response.raise_for_status()
                data = response.json()
                return LLMGenerateResponse.model_validate(data)
        except httpx.HTTPError as err:
            logger.error(
                "HTTP error during Ollama generation",
                extra={"model": self.default_model, "endpoint": endpoint_url, "error": str(err)}
            )
            raise

    async def openai_chat_generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: float = 0.2,
        stream: bool = False,
        timeout: float = 90.0,
    ) -> LLMGenerateResponse:
        # Use OpenAI-compatible chat completions endpoint (For Resume Parsing)
        endpoint_url = f"{self.url}/v1/chat/completions"
        
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self.default_model,
            "messages": messages,
            "stream": stream,
            "temperature": temperature,
            "response_format": {"type": "json_object"}
        }

        logger.info(
            "Sending prompt to OpenAI-compatible Chat API",
            extra={"model": self.default_model, "endpoint": endpoint_url, "temperature": temperature}
        )

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                for attempt in range(RATE_LIMIT_RETRIES + 1):
                    response = await client.post(endpoint_url, json=payload, headers=self._get_headers())
                    if response.status_code != 429 or attempt == RATE_LIMIT_RETRIES:
                        break
                    wait = _rate_limit_wait_seconds(response, attempt)
                    logger.warning(
                        "LLM rate limit hit, retrying",
                        extra={
                            "model": self.default_model,
                            "attempt": attempt + 1,
                            "wait_seconds": wait,
                            "detail": response.text[:300],
                        },
                    )
                    await asyncio.sleep(wait)
                response.raise_for_status()
                data = response.json()
                
                # Extract the text content from the OpenAI format
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                
                # Map back to our internal response schema
                return LLMGenerateResponse(
                    model=data.get("model", self.default_model),
                    response=content,
                    done=True
                )
        except httpx.HTTPError as err:
            logger.error(
                "HTTP error during OpenAI-compatible generation",
                extra={"model": self.default_model, "endpoint": endpoint_url, "error": str(err)}
            )
            raise

    async def generate_request(self, request: LLMGenerateRequest) -> LLMGenerateResponse:
        return await self.generate(
            prompt=request.prompt,
            system=request.system,
            temperature=request.temperature,
            stream=request.stream,
            timeout=request.timeout,
        )

    async def chat(
        self,
        messages: List[Union[Dict[str, str], LLMChatMessage]],
        temperature: float = 0.2,
        timeout: float = 90.0,
    ) -> LLMChatResponse:
        endpoint_url = f"{self.url}/api/chat"
        formatted_messages = [
            m.model_dump() if isinstance(m, LLMChatMessage) else m
            for m in messages
        ]
        payload = {
            "model": self.default_model,
            "messages": formatted_messages,
            "stream": False,
            "options": {"temperature": temperature},
        }

        logger.info(
            "Sending chat payload to Ollama Cloud",
            extra={"model": self.default_model, "endpoint": endpoint_url, "message_count": len(messages), "temperature": temperature}
        )

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(endpoint_url, json=payload, headers=self._get_headers())
                response.raise_for_status()
                data = response.json()
                return LLMChatResponse.model_validate(data)
        except httpx.HTTPError as err:
            logger.error(
                "HTTP error during Ollama chat",
                extra={"model": self.default_model, "endpoint": endpoint_url, "error": str(err)}
            )
            raise

    async def chat_request(self, request: LLMChatRequest) -> LLMChatResponse:
        return await self.chat(
            messages=request.messages,
            temperature=request.temperature,
            timeout=request.timeout,
        )
