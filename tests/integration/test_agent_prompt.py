
def test_prompt_names_every_mission_so_other_missions_can_be_routed(client_with_llm, run_scenario_llm):
    run_scenario_llm("scenarios/day_and_night_patrol.txt")
    agent = client_with_llm.app.state.container.agent
    prompt = agent._system_prompt(1)
    assert "looking at mission 1" in prompt
    assert "1: 't' (text)" in prompt and "use that mission's id" in prompt
