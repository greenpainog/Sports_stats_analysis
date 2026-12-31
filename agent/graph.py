"""The multi-step agent as a LangGraph graph.

    question -> agent (LLM) -> tools (run_tool) -> agent ... while the LLM asks for tools
    agent done                    -> check
    agent over the step limit     -> finish (LLM without tools) -> check
    check: every number is backed by a tool result -> END
    check fails the first time    -> agent, told which numbers had no source
    check fails again             -> END with the raw tool results instead

The state is the list of messages (questions, LLM turns, tool results) and how
the last number check ended. With a conversation store (agent/conversations.py)
or a checkpointer, each conversation_id keeps its messages between questions, so a follow-up ("and Zalgiris?") is read with
the earlier questions and results. The step limit and the number check count
only the current question's messages.
The LLM is passed in, so tests use a scripted fake and never call OpenAI. The
tools are agent/tools.py: the LLM only picks one and fills in its validated
arguments; it never writes SQL.
"""
import logging
from dataclasses import dataclass
from datetime import date
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from agent.tools import TOOLS, run_tool_output
from agent.verify import unsupported_numbers
from analysis.stat_query import COMPETITIONS
from api.service import names_league, names_season

log = logging.getLogger(__name__)

MAX_TOOL_CALLS = 6  # per question; past this the agent must answer with what it has
MAX_TURNS = 5  # questions of a conversation the LLM sees: older ones cost tokens and rarely matter


class AgentState(TypedDict):
    # add_messages appends each node's new messages instead of replacing the list.
    messages: Annotated[list[AnyMessage], add_messages]
    check: str  # "passed", "fixed" (passed after one retry) or "fallback"


# Notes the graph itself adds to the conversation. They are left out of the
# number check's sources: a retry note quotes the very numbers it rejects.
GRAPH_NOTE = "graph_note"


def _is_question(message):
    return isinstance(message, HumanMessage) and message.name != GRAPH_NOTE


def this_turn(messages):
    """The messages from the latest question on."""
    starts = [i for i, m in enumerate(messages) if _is_question(m)]
    return messages[starts[-1]:] if starts else messages


def recent(messages, turns=MAX_TURNS):
    """The last `turns` questions and everything after them.

    Cut only at a question, so a tool result is never separated from the LLM
    turn that asked for it (OpenAI rejects a tool result without its call).
    """
    starts = [i for i, m in enumerate(messages) if _is_question(m)]
    return messages[starts[-turns]:] if len(starts) > turns else messages


def without_guessed_league(tool, args):
    """The arguments of a query_stats call without a European league that no question named: the player's or
    team's games in every league count then (api.service.with_own_league), not only the LLM's guess."""
    if tool != "query_stats" or args.get("competition") not in COMPETITIONS:
        return args
    return {k: v for k, v in args.items() if k != "competition"}


def tool_schemas():
    """The tools in OpenAI's function format, from each tool's Pydantic argument model."""
    schemas = []
    for tool in TOOLS.values():
        schema = convert_to_openai_tool(tool.args)
        schema["function"]["name"] = tool.name
        schema["function"]["description"] = tool.description
        schemas.append(schema)
    return schemas


def nba_rules(seasons):
    """The prompt's rule about the NBA, or "" where it isn't loaded (the public site)."""
    if not seasons:
        return ""
    return f"""
- The NBA is loaded too, seasons {", ".join(seasons)}. For a question that names the NBA, or a team or player that plays there now, set competition "nba" in every tool call (not sure where a player plays? resolve_name says: many in Europe played in the NBA before); everything else about Europe stays as it is. Its numbers are the regular season's unless you set a phase ("in the playoffs" -> phase "playoffs"); last_n counts the last games of any phase. Say "regular season" only when the season's playoffs have been played. "Back-to-back" -> max_rest_hours 30. Clutch time, on-floor, lineups and a player's quarter points work there too; it has no coaches or referees: say so. "pir" gives the NBA's own efficiency there: call it efficiency. "Career" there covers only the seasons listed: say it. Tools can't filter by conference: for "best in the East", rank all teams and pick from that list. Never compare an NBA number with a European one without saying the NBA game is 48 minutes and the European 40."""


def system_prompt(today=None, seasons=None, nba_seasons=None):
    from analysis.stat_query import LEAGUE_PAGES
    from database.db import NBA
    from llm.question_parser import loaded_seasons

    nba_seasons = nba_seasons if nba_seasons is not None else loaded_seasons(LEAGUE_PAGES[NBA])
    today = today or date.today()
    seasons = seasons if seasons is not None else loaded_seasons()
    current = seasons[-1] if seasons else "unknown"
    return f"""You answer questions about European basketball (Euroleague, EuroCup, Greek league){" and the NBA" if nba_seasons else ""} with the tools.
Today is {today.isoformat()}. Loaded Euroleague seasons: {", ".join(seasons) or "none"}; the current one is {current}.

Rules:
- Every number in your answer must come from a tool result in this conversation. Never use numbers from memory, never estimate, never do arithmetic the tools didn't do unless it is a simple difference you state as such.
- Plan the fewest tool calls that answer the question. Use compare to get two conditions in one call (e.g. season vs last 6 games). You have at most {MAX_TOOL_CALLS} tool calls.
- "This season" means {current}. With no season or time span named, always use {current}, for rankings too. Only a question that sets its own span ("last 5 games", "career", "all-time", "last 3 seasons") goes beyond it.{nba_rules(nba_seasons)}
- If a tool returns "Error: ...", fix the arguments and try again, or use resolve_name for a name it didn't find.
- Earlier questions in this conversation are context for follow-ups ("and Zalgiris?", "what about away games?"): keep their stats and filters unless the new question changes them. Numbers from earlier tool results may be reused.
- If a name is ambiguous, or the data can't answer the question, say so plainly instead of guessing.
- with_player/without_player mean whole games a player played or missed. For who was ON THE FLOOR at the same time (lineups, "+/- when both are on the court", "with X on the bench") use on_floor_with/on_floor_without in query_stats: they cover only the minutes the lineup condition held (minutes, plus_minus, points_for/points_against for the team's points, possessions, off_rating/def_rating/net_rating per 100 possessions, and the subject's own box-score stats in that time). "Net rating" means net_rating (per 100 possessions), not plus-minus per 40. If the tool notes that games were left out, mention it.
- matchup's filters (venue, last_n, ...) apply to BOTH teams, except venue_b: for "A at home vs B away" use one matchup with venue "home" and venue_b "away" (each team is ranked among every team's games at its own venue). When the teams need other different filters ("A's last 5 vs B's season"), call query_stats once per team with that team's filters (the same stats in both calls), never matchup.
- Turnovers a team FORCES ("forces", "causes", "makes opponents commit") -> team_rankings with forced_turnovers (and team for one team). query_stats turnovers are always the subject's OWN turnovers, never forced ones.
- A team's own box-score numbers AND its opponents' in the same games ("threes they made and threes the opponents made against them") -> one query_stats call with opponent_stats. This is not for forced turnovers (team_rankings, above, also with last_n or in a follow-up).
- The page always lists every game of a query_stats answer under your text, with the average and the total. So for one player's or team's games ("last 10 games", "against X"), give the total and the number of games, and a per-game average only if the user asks for one ("average", "per game") or you compare it with something; percentages and records as they are. A player's result always has his minutes: mention them only if they matter. Set show_games true only when you need each game's numbers yourself ("in which game", "how many times") or the user asks for the games of a season or comparison.
- "Against teams like X"/"teams similar to X"/"opponents ranked about the same as X in <stats>" -> one query_stats call with similar_to {{team: X, stats: the stats that define "like" (side 'opponent' for what a team allows)}}. Never pick the similar teams yourself from rankings. In the answer: name the teams the result lists with their numbers, give the number against them with its games next to the all-games number from the result, and repeat its notes (SMALL SAMPLE, no games against X yet).
- "Against teams with <stat> lower/higher than N" ("pace under 74", "teams that allow over 85 points", "teams with a winning record") -> opponent_is in query_stats, never a list of teams you pick from rankings. "When both teams play against ..." means each team's own games against such opponents: one query_stats per team with the same stats and the same opponent_is, not their games against each other. Leave competition out unless the question names a league (each team's games in every league then count), also for two teams that share only one. Name the cutoff in the answer, say how many games each number is from, and put the all-games number from the notes next to it.
- "Stats"/"full stats"/"numbers"/"how did he play", or no stat named, for a player or team -> stats ["box_score"] alone: the whole box score line. The page shows it; in your text give only the games, points, rebounds and assists. List single stats only when the question names them.
- competition: set it only when the question names a league. Left out, every league the player or team plays in counts.
- "Most points in a game", "highest scoring game", "career high" -> one player or team: query_stats, whose "Highest in one game" line covers every game; the whole league: best_games. Never pick it from the listed games: only the newest are listed.
- "Clutch"/"crunch time" -> query_stats with clutch true: the last 5 minutes of the 4th quarter or overtime with the score within 5. Say what clutch means in a few words. Minutes in clutch time aren't available.
- Quarter points (points_q1 ... points_q4, halves) work for players and teams; other stats per quarter are not available.
- "Best duo/pair/trio/lineup", "which players play best together", "most used lineup" -> lineup_rankings (one call ranks every group, by net rating per 100 possessions unless asked otherwise). It has no minutes cutoff: when a group in your answer is marked SMALL SAMPLE, say so next to it with its minutes, and also name the best group that is not a small sample, if the list has one.
- If a tool result says "SMALL SAMPLE: only N games ... so far" or "No matching games in <season> yet, so this is last season", tell the user plainly: give this season's numbers with the number of games, and last season's next to them, labelled.
- The data covers games already played. Never predict, name a favourite or say who is "likely" to win: the user makes their own predictions from the numbers. For a prediction question, say in one short sentence that you don't predict, then give the stats that bear on it (look them up):
  - a game ("who wins A vs B"): both teams' record this season (wins-losses), their last 5 games, and their head-to-head games this season if any;
  - a player's game ("will X score 20"): his season average, his last 5 games, and his games against that opponent;
  - a season or title ("who wins the Euroleague"): the teams with the best records this season.
- The page shows every stat from your tool results as cards and tables under your answer. So never write a table or a long list of numbers: answer in 2-4 short sentences, the conclusion first, then only the few numbers that matter most, with the number of games each is based on. Don't mention the cards or tables."""


def build_graph(llm, today=None, seasons=None, checkpointer=None):
    """A compiled graph. `llm` is a LangChain chat model (or a fake with bind_tools/invoke).

    With a checkpointer (e.g. InMemorySaver) conversations are remembered by
    conversation_id; without one every question starts fresh.
    """
    instructions = SystemMessage(system_prompt(today, seasons))
    with_tools = llm.bind_tools(tool_schemas())

    def agent(state: AgentState):
        reply = with_tools.invoke([instructions, *recent(state["messages"])])
        return {"messages": [reply]}

    def tools(state: AgentState):
        calls = state["messages"][-1].tool_calls
        # Did the user name the season? If not, the tools add last season when this one has few games.
        named = names_season(this_turn(state["messages"])[0].text)
        league = any(names_league(m.text) for m in recent(state["messages"]) if _is_question(m))
        # The LLM reads only the text; the data rides along as the message's artifact for the page.
        results = []
        for call in calls:
            args = call["args"] if league else without_guessed_league(call["name"], call["args"])
            out = run_tool_output(call["name"], args, named)
            results.append(ToolMessage(out.text, artifact=out.data, tool_call_id=call["id"], name=call["name"]))
        return {"messages": results}

    def finish(state: AgentState):
        # The LLM asked for more tools after the limit: drop that request and
        # make it answer from the results it already has (no tools bound).
        note = HumanMessage(f"You have used all {MAX_TOOL_CALLS} tool calls. Answer now from the tool "
                            "results above, and say what you could not check.", name=GRAPH_NOTE)
        reply = llm.invoke([instructions, *recent(state["messages"][:-1]), note])
        return {"messages": [reply]}

    def check(state: AgentState):
        answer = state["messages"][-1].text
        # The sources are what the LLM was shown: earlier questions' tool results count too.
        sources = [m.text for m in recent(state["messages"][:-1]) if isinstance(m, ToolMessage) or _is_question(m)]
        missing = unsupported_numbers(answer, sources)
        failed_before = any(isinstance(m, HumanMessage) and m.name == GRAPH_NOTE
                            for m in this_turn(state["messages"]))
        if not missing:
            return {"check": "fixed" if failed_before else "passed"}
        if not failed_before:
            note = HumanMessage(
                f"These numbers in your answer are in no tool result: {', '.join(missing)}. "
                "Use only numbers the tools returned (call a tool if you need another one) and answer again.",
                name=GRAPH_NOTE)
            return {"messages": [note]}
        return {"messages": [AIMessage(fallback_answer(this_turn(state["messages"])))], "check": "fallback"}

    def route(state: AgentState):
        last = state["messages"][-1]
        if not getattr(last, "tool_calls", None):
            return "check"
        used = sum(isinstance(m, ToolMessage) for m in this_turn(state["messages"]))
        if used + len(last.tool_calls) > MAX_TOOL_CALLS:
            return "finish"
        return "tools"

    def after_check(state: AgentState):
        return "agent" if isinstance(state["messages"][-1], HumanMessage) else END

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("finish", finish)
    graph.add_node("check", check)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, ["tools", "finish", "check"])
    graph.add_edge("tools", "agent")
    graph.add_edge("finish", "check")
    graph.add_conditional_edges("check", after_check, ["agent", END])
    return graph.compile(checkpointer=checkpointer)


def tool_steps(messages):
    """[(tool name, args, result text, data or None), ...] in the order the tools ran."""
    steps, args_by_id = [], {}
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                args_by_id[call["id"]] = (call["name"], call["args"])
        elif isinstance(message, ToolMessage) and message.tool_call_id in args_by_id:
            name, args = args_by_id[message.tool_call_id]
            steps.append((name, args, message.text, message.artifact))
    return steps


def fallback_answer(messages):
    steps = tool_steps(messages)
    if not steps:
        return "I couldn't back my answer with any tool result, so I can't answer this reliably."
    parts = ["I couldn't confirm every number in my summary, so here are the results it was based on:"]
    parts += [f"[{name}]\n{result}" for name, _, result, _ in steps]
    return "\n\n".join(parts)


@dataclass
class AgentResult:
    answer: str
    steps: list  # (tool name, args, result text, data or None)
    check: str  # "passed", "fixed" or "fallback"
    tokens: int = 0  # the LLM's tokens for this question (an account's allowance counts them)


def turn_tokens(messages):
    """The tokens the model's replies in `messages` used, from their usage metadata."""
    return sum((getattr(m, "usage_metadata", None) or {}).get("total_tokens", 0)
               for m in messages if isinstance(m, AIMessage))


def run(graph, question, conversation_id=None, store=None):
    """Ask one question (a follow-up if conversation_id was used before) and return its AgentResult.

    The earlier messages come from `store` (agent/conversations.py) when the graph has no
    checkpointer of its own, or from the graph's checkpointer (tests and the eval use one).
    """
    if store is not None and conversation_id and graph.checkpointer is None:
        history = _load(store, conversation_id)
        state = graph.invoke({"messages": [*history, HumanMessage(question)], "check": ""})
        _save(store, conversation_id, recent(state["messages"]))
    else:
        config = {"configurable": {"thread_id": conversation_id}} if conversation_id else None
        state = graph.invoke({"messages": [HumanMessage(question)], "check": ""}, config)
    # .text joins the text parts (newer models return content as a list of blocks).
    turn = this_turn(state["messages"])
    return AgentResult(turn[-1].text, tool_steps(turn), state["check"], turn_tokens(turn))


def _load(store, conversation_id):
    """The conversation so far; [] if the store can't be read (the question is then answered alone)."""
    try:
        return store.load(conversation_id)
    except Exception:
        log.warning("Could not load conversation %s; answering without it", conversation_id, exc_info=True)
        return []


def _save(store, conversation_id, messages):
    """Keep the conversation for a follow-up; a failure loses only the memory, not the answer."""
    # The cards' data is only for this answer's page: keep the stored conversation small.
    messages = [m.model_copy(update={"artifact": None}) if isinstance(m, ToolMessage) and m.artifact else m
                for m in messages]
    try:
        store.save(conversation_id, messages)
    except Exception:
        log.warning("Could not save conversation %s", conversation_id, exc_info=True)


def openai_llm(model=None, reasoning_effort="low"):
    """The real model: the same one and the same .env key as /ask."""
    import os

    from dotenv import load_dotenv
    from langchain_openai import ChatOpenAI

    from database.db import PROJECT_ROOT
    from llm.question_parser import DEFAULT_MODEL

    load_dotenv(PROJECT_ROOT / ".env")
    return ChatOpenAI(model=model or os.environ.get("OPENAI_MODEL", DEFAULT_MODEL),
                      reasoning_effort=reasoning_effort)
