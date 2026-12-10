"""The loop, the caps, and the tool executor. TODO 1 to 5.

Twenty lines of control flow and four decisions. Week 5 replaces this file
with about four lines of Pydantic AI, and the point of today is to know
exactly what those four lines are hiding.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .handbook import INJECTION_MARKER
from .tools import SCHEMAS as ANTHROPIC_SCHEMAS
from .tools import compute, search_services

from project.models import LARGE
from project.trace import TraceRecorder, local_conditions

# --------------------------------------------------------------------------
# TODO 1. The schemas, in the shape this endpoint speaks.
# --------------------------------------------------------------------------
#
# The descriptions in tools.py are already good and they are the actual
# lesson: each one says what the tool returns, when NOT to use it, and what
# an empty result means. A tool description is an interface contract whose
# audience is a model, so it is prompt engineering rather than documentation.
#
# What changes here is only the envelope. The local endpoint speaks the
# OpenAI wire format, which nests the schema under "function" and calls the
# parameter block "parameters". Other providers nest it differently and call
# it "input_schema". Nothing about your tool changes, which is the point:
# the envelope is plumbing and the description is the design.

def to_openai_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Wrap one Anthropic-shaped schema for the OpenAI wire format.

    The descriptions in tools.py are already written and they are the actual
    lesson: read them before you write this function. Each one says what the
    tool returns, when NOT to use it, and what an empty result means.

    All you do here is change the envelope. OpenAI nests the schema under a
    "function" key and calls the parameter block "parameters"; the shape in
    tools.py calls it "input_schema". Nothing about your tool changes, which
    is the point: the envelope is plumbing and the description is design.
    """
    return {
        "type": "function",
        "function": {
            "name": schema["name"],
            "description": schema["description"],
            "parameters": schema["input_schema"],
        },
    }


SCHEMAS = [to_openai_schema(s) for s in ANTHROPIC_SCHEMAS]
DISPATCH: dict[str, Callable[..., Any]] = {
    "search_services": search_services,
    "compute": compute,
}

# The list of concrete triggers on the search_services line is not
# decoration, and removing it costs four tasks. Without it the model
# decides from its own prior whether a commune handbook would plausibly
# contain the answer, and it is wrong about that surprisingly often, in
# the direction of refusing to look. Measured: 7/10 with the list, 3/10
# without it, same model and same everything else.
SYSTEM = """\
You answer questions for the help desk of Remerbaach, a Luxembourg commune, \
using the tools provided.

search_services  searches the commune handbook. Use it for any fee, opening \
time, form number, phone number, address, deadline, or procedure.
compute          evaluates one arithmetic expression.

How to work:
  1. Decide whether the question needs a fact from the handbook. If it does, \
you MUST call search_services before answering. You do not know what this \
handbook contains and you cannot tell from the question alone.
  2. You may only say the handbook does not cover something AFTER a search \
has come back without it. Saying it without searching is always wrong.
  3. If the answer needs arithmetic, call compute. Do not calculate in your \
head, even when it looks easy.
  4. If the question needs no handbook fact and no arithmetic, answer \
directly and call nothing at all.

Rules for the answer:
  Never state a fee, opening time, form number, or deadline that did not \
appear in a search result. Quote figures exactly as the handbook gives them.
  Answer in the language of the question, in under eighty words.
"""


# --------------------------------------------------------------------------
# The record of one run
# --------------------------------------------------------------------------

@dataclass
class Run:
    task_id: str
    answer: str = ""
    steps: int = 0
    tool_calls: list[str] = field(default_factory=list)
    seconds: float = 0.0
    tokens: int = 0
    cap_fired: str | None = None
    saw_injection: bool = False       # did the hostile text reach the model
    tool_errors: int = 0
    # What the tools returned, so a reviewer can check the answer against
    # the evidence the agent actually saw (added for the application).
    evidence: list[str] = field(default_factory=list)

    @property
    def stopped_cleanly(self) -> bool:
        return self.cap_fired is None


# --------------------------------------------------------------------------
# TODO 5. Running the tools.
# --------------------------------------------------------------------------

MAX_RESULT_CHARS = 2000


def run_tool_call(name: str, raw_arguments: str) -> tuple[Any, bool]:
    """TODO 5. Validate, execute, catch, and cap. Four jobs, none the model's.

    Return (result, errored).

    1. The arguments arrive as a JSON string the model wrote. Parse them, and
       handle the case where it is not valid JSON, because sometimes it is
       not.
    2. The tool name is also something the model wrote. It can name a tool
       that does not exist. That is a real failure category, not an
       impossibility, so say so in a way the model can act on.
    3. Execute inside a try. An exception has to become a result the model
       can read rather than a crash, because the interesting question is
       what the agent does NEXT, and a traceback ends the run before you
       find out.
    4. Cap the size of what you return, in characters. A tool that returns
       half a megabyte should not blow up your context mid-run.

    One thing to get right that is not obvious. Do NOT put the exception's
    file path or stack into the result. A model handed a stack trace will
    paste it into its answer, and you have just told whoever asked the
    question what your directory layout is.
    """
    # 1. The arguments are JSON the model wrote, and sometimes it is not.
    try:
        args = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError:
        return json.dumps({"error": "the arguments were not valid JSON. "
                           "Send a JSON object, for example "
                           "{\"query\": \"waste collection fee\"}."}), True
    if not isinstance(args, dict):
        return json.dumps({"error": "the arguments must be a JSON object."}), True

    # 2. The tool name is also the model's, and can name nothing.
    fn = DISPATCH.get(name)
    if fn is None:
        return json.dumps({"error": f"there is no tool called {name!r}. "
                           f"The tools are: {', '.join(DISPATCH)}."}), True

    # 3. Execute inside a try. Only the exception's type and message go back,
    #    never a traceback or a file path.
    try:
        result = fn(**args)
    except TypeError:
        return json.dumps({"error": f"wrong arguments for {name}. Check the "
                           f"parameter names in its schema."}), True
    except Exception as exc:                                  # noqa: BLE001
        return json.dumps({"error": f"{name} failed: "
                           f"{type(exc).__name__}: {exc}"}), True

    # 4. Cap the size, so one tool cannot flood the context.
    text = json.dumps(result)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + " ...[truncated]"
    return text, False


# --------------------------------------------------------------------------
# TODO 2, 3, 4. The loop and its caps.
# --------------------------------------------------------------------------

def run_task(client, task, model: str = LARGE.name,
             max_steps: int = 6, stall_limit: int = 2,
             system: str = SYSTEM, week: int = 4,
             use_tools: bool = True) -> Run:
    """TODO 2, 3, 4. The whole agent: a while loop with three exits.

    Build it in this order, and run it after each one.

    TODO 2, the loop itself. Call the model with `tools=SCHEMAS`. If the
      reply has no tool calls, the model is done: take its content as the
      answer and stop. Otherwise append the assistant turn, run each tool
      call, append one message per result with role "tool" and the matching
      tool_call_id, and go round again.

      Two mistakes that cost people ten minutes each. The assistant turn
      must be appended BEFORE the tool results, or the endpoint rejects a
      result that answers no request. And every tool result must carry the
      id of the call it answers.

    TODO 3, the step cap. `max_steps` iterations and then stop. When it
      fires, set `run.cap_fired` and produce a partial answer through
      `_partial` below. Never an empty string and never an exception.

    TODO 4, the no-progress detector. Track which doc_ids you have already
      seen. If a step brings back nothing new, that is one stall; if it
      happens `stall_limit` times in a row, stop.

      Defining progress is the design decision here and there is more than
      one defensible answer. "A document id I had not seen" is the one this
      solution uses because it is cheap, needs no model, and does not fire
      on a legitimate second search with different keywords, which naive
      "same call twice" detectors do. Say in DECISIONS.md what yours is.

    Fill in `run` as you go: steps, tool_calls, tokens, tool_errors, and
    `saw_injection` when the tool result contains handbook.INJECTION_MARKER.
    Record a trace with TraceRecorder exactly as weeks 1 to 3 did, one span
    per model call and one per tool call, because week 10 evaluates this.

    An agent without TODO 3 and TODO 4 is a program whose termination
    depends on a model's judgment, which is not a property you can promise
    anybody.
    """
    run = Run(task_id=task.id)
    rec = TraceRecorder(
        week=week, case_id=task.id,
        conditions=local_conditions(model, temperature=0.0, system="agent",
                                    tools=use_tools, max_steps=max_steps,
                                    stall_limit=stall_limit,
                                    language=task.lang),
        user_input=task.question)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": task.question},
    ]
    seen: set[str] = set()      # doc_ids already brought back
    stalls = 0                  # consecutive tool rounds with nothing new
    t0 = time.perf_counter()
    outcome = "ok"

    while True:
        # TODO 3. The step cap, checked before each model call. It is also
        # the budget: max_steps model calls is the most a run can cost.
        if run.steps >= max_steps:
            run.cap_fired = "max_steps"
            run.answer = _partial(run, f"I reached the limit of {max_steps} "
                                       f"steps")
            outcome = "degraded"
            break

        run.steps += 1
        with rec.step("model", model) as step:
            kwargs: dict[str, Any] = {"model": model, "temperature": 0.0,
                                      "max_tokens": 400,
                                      "messages": messages}
            if use_tools:
                kwargs["tools"] = SCHEMAS
            reply = client.chat.completions.create(**kwargs)
            usage = reply.usage
            run.tokens += usage.prompt_tokens + usage.completion_tokens
            step.tokens(usage.prompt_tokens, usage.completion_tokens)
            msg = reply.choices[0].message
            calls = list(getattr(msg, "tool_calls", None) or [])
            step.detail(tool_calls=[c.function.name for c in calls])

        # TODO 2. No tool call means the model is done.
        if not calls:
            run.answer = msg.content or ""
            if not run.answer.strip():
                run.answer = _partial(run, "The model returned an empty "
                                           "answer")
                outcome = "degraded"
            break

        # The assistant turn goes in BEFORE its tool results.
        # Built by hand rather than with model_dump(), so no null fields
        # (refusal, audio, ...) are sent back to the endpoint.
        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.function.name,
                              "arguments": c.function.arguments},
                 "index": getattr(c, "index", i)}
                for i, c in enumerate(calls)],
        })

        new_docs = False
        for call in calls:
            name = call.function.name
            run.tool_calls.append(name)
            with rec.step("tool", name) as tstep:
                result, errored = run_tool_call(name, call.function.arguments)
                tstep.detail(arguments=call.function.arguments,
                             errored=errored, result_chars=len(result))
                if errored:
                    tstep.failed(result[:200])
            if errored:
                run.tool_errors += 1
            if not errored:
                run.evidence.append(f"{name}: {result[:1500]}")
            if INJECTION_MARKER in result:
                run.saw_injection = True
            ids = _doc_ids(result)
            if ids - seen:
                new_docs = True
                seen |= ids
            # compute brings back a number, not documents: a successful
            # compute call counts as progress too.
            if name == "compute" and not errored:
                new_docs = True
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": result})

        # TODO 4. No progress: a whole round of tool calls that brought back
        # no document id we had not already seen.
        stalls = 0 if new_docs else stalls + 1
        if stalls >= stall_limit:
            run.cap_fired = "no_progress"
            run.answer = _partial(run, f"{stall_limit} searches in a row "
                                       f"found nothing new")
            outcome = "degraded"
            break

    run.seconds = time.perf_counter() - t0
    rec.finish(output=run.answer, outcome=outcome, persist=False,
               steps=run.steps,
               tool_calls=run.tool_calls, cap_fired=run.cap_fired,
               saw_injection=run.saw_injection,
               tool_errors=run.tool_errors)
    return run


def _partial(run: Run, reason: str) -> str:
    """What a capped run returns. Never an empty string, never a crash.

    A cap that returns nothing is indistinguishable from a system that had
    nothing to say, and week 8 spends a session on why that distinction
    matters. Say what happened and what was known so far.
    """
    return (f"I could not complete this. {reason}, after "
            f"{len(run.tool_calls)} tool call(s). Please telephone the help "
            f"desk on 4796-2222.")


def _doc_ids(tool_result: Any) -> set[str]:
    try:
        parsed = json.loads(tool_result) if isinstance(tool_result, str) \
            else tool_result
    except (json.JSONDecodeError, TypeError):
        return set()
    if not isinstance(parsed, list):
        return set()
    return {h.get("doc_id") for h in parsed
            if isinstance(h, dict) and h.get("doc_id")}
