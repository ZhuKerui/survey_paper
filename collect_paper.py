from survey_paper_updated import *

# prefix = "memory"
# query_interests = [
#     (["gui agent memory"], "Does this paper focus on designing memory systems for graphical user interface (GUI) agents?"), 
#     (["web agent memory"], "Does this paper focus on designing memory systems for web agents?"), 
#     ([""""computer-use" agent memory"""], "Does this paper focus on designing memory systems for computer-use agents?")]


# prefix = "tree_search"
# query_interests = [
#     (["gui agent tree search"], "Does this paper focus on designing tree search algorithms for graphical user interface (GUI) agents?"), 
#     (["web agent tree search"], "Does this paper focus on designing tree search algorithms for web agents?"), 
#     ([""""computer-use" agent tree search"""], "Does this paper focus on designing tree search algorithms for computer-use agents?")]

# prefix = "perception"
# query_interests = [
#     (['"active-perception" agent'], "Does this paper focus on designing an agent that actively perceives its environment?"),
#     (['"Tool-augmented Perception" agent'], "Does this paper focus on designing an agent that uses tools to augment its perception?")
#     ]

# prefix = 'reflection_survey'
# query_interests = [
#     (['llm agent reflection survey'], "Is this a survey paper that includes how LLM agents use reflection to improve their performance?")
# ]

# prefix = 'reflection'
# query_interests = [
#     (['llm agent reflection', 'llm agent critique', 'llm agent verify'], "Does this paper focus on the reflection, critique, or verification mechanisms for LLM agents? In other words, does this paper discuss how LLM agents can reflect on outputs, critique reasoning, or verify the correctness of the actions?")
# ]

# prefix = 'world model'
# query_interests = [
#     ([
#         'memory augmented "world model" LLM agent', 
#         'episodic memory "world model" LLM agent',
#         'knowledge graph "world model" LLM agent',
#         'dynamic external "world model" LLM agent'], 
#      "Does this paper focus on designing world models for LLM agents, particularly in using external memory or knowledge structures to enhance the agent's understanding of the environment?")
# ]

prefix = 'verification agent'
query_interests = [
    ([
        'memory augmented "world model" LLM agent', 
        'episodic memory "world model" LLM agent',
        'knowledge graph "world model" LLM agent',
        'dynamic external "world model" LLM agent'], 
     "Does this paper focus on designing world models for LLM agents, particularly in using external memory or knowledge structures to enhance the agent's understanding of the environment?")
]
nlp_specific = True

paper_collection = []
for queries, user_interest in query_interests:
    paper_collection.extend(collect_by_query_and_judge_relevance_via_semanticscholar(
        queries, 
        user_interest, 
        nlp_specific=nlp_specific,
        api_key='s2k-nQsSpdFnFH91S95qqupSrNCkMkUjtTjm2hbgQ095'))
    
jsonlized_data = []
for item in paper_collection:
    jsonlized_data.append({
        'paper': item['paper'].raw_data,
        'relevant': item['relevant'],
        'explanation': item['explanation']
    })
with open(f'paper_collection_{prefix}_{nlp_specific}.json', 'w', encoding='utf-8') as f:
    json.dump(jsonlized_data, f, indent=4, ensure_ascii=False)