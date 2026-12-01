import warnings

from langchain_core.messages import AIMessage, HumanMessage

from agent.manager import AgentAnswer, Citation, checkpoint_serde


def test_answer_round_trips_without_warning():
    serde = checkpoint_serde()
    state = {"structured_response": AgentAnswer(answer="ok", citations=[Citation(kind="frame", id=3)],
                                                recommendations=["check gate"]),
             "messages": [HumanMessage("hi"), AIMessage("hello")]}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        back = serde.loads_typed(serde.dumps_typed(state))
    assert back["structured_response"] == state["structured_response"]
    assert back["messages"][1].content == "hello"
