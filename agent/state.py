from typing import Annotated, Any, TypedDict

from langgraph.graph.message import add_messages


def latest(old: Any, new: Any) -> Any:
  """The newest value wins. For keys the resume endpoint sets: when a run was cut off (the
  automation server restarted mid-run), its first resume's values are still pending, and a plain
  key would refuse the second resume's ("Can receive only one value per step")."""
  return new


class State(TypedDict):
  user_id: str
  messages: Annotated[list, add_messages]
  user_profile: dict[str, Any]
  structured_profile: dict[str, Any]
  raw_jobs: list[dict[str, Any]]
  scored_jobs: list[dict[str, Any]]
  tailored_assets: dict[
      str, str
  ]  # Stores generated cover letters or resume highlights
  route_intent: str  # "chat" or "job_search" — decided by the router node
  chat_response: str  # The LLM's conversational reply when route_intent is "chat"
  time_filter: str  # Time filter (Google-style codes): "qdr:d" (24h), "qdr:w" (1 week), "qdr:m" (1 month)
  selected_jobs: list[dict[str, Any]]  # Jobs the user selected from the card UI
  application_results: list[dict[str, Any]]  # Results from auto-apply agent (per job: success, status, log)
  real_apply: Annotated[bool, latest]  # set on resume: real browser auto-apply (True) or the dry run (False)
  chat_summary: str  # running summary of chat messages older than the last 10 (general_chat_node)
  summary_upto: int  # how many chat messages the summary covers
  session_id: Annotated[str, latest]  # set on resume: the chat this run belongs to (saved with the run record)
