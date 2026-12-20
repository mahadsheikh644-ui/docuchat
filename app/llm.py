"""Answer writers. ClaudeAnswerer streams Claude's reply; OfflineAnswerer needs no credentials."""

import logging
import re
from collections.abc import AsyncIterator
from typing import Protocol

import anthropic

from app.rag import build_messages, system_prompt
from app.vectorstore import Hit

log = logging.getLogger("docuchat.llm")


class AnswerError(Exception):
    """A problem to show the customer as a friendly message (details go to the server log)."""


class Answerer(Protocol):
    def stream(self, *, bot_name: str, fallback_contact: str, question: str,
               history: list[dict], hits: list[Hit]) -> AsyncIterator[str]: ...


class ClaudeAnswerer:
    def __init__(self, model: str, effort: str, max_tokens: int,
                 client: anthropic.AsyncAnthropic | None = None):
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self._client = client

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        # Created on first use, so the app starts even before credentials are set up.
        # Credentials: ANTHROPIC_API_KEY, or a profile from `ant auth login`.
        if self._client is None:
            self._client = anthropic.AsyncAnthropic()
        return self._client

    async def stream(self, *, bot_name, fallback_contact, question, history, hits):
        try:
            async with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system_prompt(bot_name, fallback_contact),
                messages=build_messages(question, history, hits),
                output_config={"effort": self.effort},
                # If a safety check declines the request, the API retries it on a fallback
                # model inside the same call instead of returning nothing.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            log.error("Claude API credentials missing or invalid: %s", exc)
            raise AnswerError("The assistant isn't set up yet (no Claude API credentials).") from exc
        except anthropic.RateLimitError as exc:
            log.warning("Claude API rate limited after retries: %s", exc)
            raise AnswerError("The assistant is busy right now. Please try again in a minute.") from exc
        except anthropic.APIStatusError as exc:
            log.error("Claude API error %s (request %s): %s", exc.status_code,
                      exc.response.headers.get("request-id"), exc.message)
            raise AnswerError("The assistant hit a problem. Please try again.") from exc
        except anthropic.APIConnectionError as exc:
            log.error("Could not reach the Claude API: %s", exc)
            raise AnswerError("The assistant can't connect right now. Please try again.") from exc

        if final.stop_reason == "refusal":
            yield "Sorry, I can't help with that here. Please contact us directly."
        elif final.stop_reason == "max_tokens":
            yield " …"
        log.info("answered: model=%s in=%s out=%s request=%s", final.model,
                 final.usage.input_tokens, final.usage.output_tokens, final._request_id)


class OfflineAnswerer:
    """No AI: shows the best matching passage. Lets the widget be demoed without credentials."""

    async def stream(self, *, bot_name, fallback_contact, question, history, hits):
        best = hits[0]
        text = best.text.split("\n", 1)[1] if best.text.startswith("[") else best.text
        text = re.sub(r"^#+\s*", "", text.strip(), flags=re.M)  # drop Markdown heading marks
        yield f"Here's what I found in {best.filename}:\n\n{text} [1]"
