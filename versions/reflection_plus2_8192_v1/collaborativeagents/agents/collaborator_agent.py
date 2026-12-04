from json_repair import repair_json
from litellm import completion as llm_completion, batch_completion as llm_batch_completion, token_counter
from collaborativeagents.mechanisms import selected
from collaborativeagents import public_evidence
from collaborativeagents.contrast import infer_contrast
from collaborativeagents.boundary import render_rules, update_boundaries, update_from_statements
from collaborativeagents.twostage import two_stage_response
from collaborativeagents.structured import StructuredOutputError
import copy
import re

from collaborativeagents.prompts import agent_system_prompt,reflective_agent_system_prompt,update_agent_notes_prompt,agent_system_prompt_no_json,reflective_agent_system_prompt_no_json,proper_scaffolding_prompt
from collaborativeagents.utils import get_conversation_string

    
class CollaboratorAgent():
    def __init__(
        self,
        model_name,
        agent_notes=None,
        with_proper_scaffolding=False,
        api_base=None,
        api_key=None,
        num_retries=10,
        max_context_tokens=16384,
        mechanisms=(),
        evidence_source="public",
    ):
        self.num_retries = num_retries
        self.model_name = model_name

        self.mechanisms = selected(mechanisms)
        self.last_failure = None
        if evidence_source not in public_evidence.SOURCES:
            raise ValueError(f"Unknown evidence source: {evidence_source}")
        self.evidence_source = evidence_source
        if "boundary" in self.mechanisms:
            agent_notes = render_rules(agent_notes or "")
        self.agent_notes = agent_notes
        self.with_proper_scaffolding = with_proper_scaffolding
        self.max_new_tokens = max_new_tokens = 8192
        self.max_context_tokens = max_context_tokens
        self.kwargs = {"temperature": 1.0, "max_tokens": max_new_tokens, "timeout": 36000000}
        if api_base and api_key:
            self.kwargs["api_base"] = api_base
            self.kwargs["api_key"] = api_key

        # Most models struggle to consistently produce JSON responses, so we default to self.no_json = True
        self.no_json = True
        if "Llama-3.3-70B-Instruct" not in self.model_name:
            if agent_notes:
                self.system_prompt = reflective_agent_system_prompt_no_json.format(max_new_tokens=max_new_tokens, agent_notes=agent_notes)
            else:
                self.system_prompt = agent_system_prompt_no_json.format(max_new_tokens=max_new_tokens)
        else:
            self.no_json = False
            if agent_notes:
                self.system_prompt = reflective_agent_system_prompt.format(max_new_tokens=max_new_tokens, agent_notes=agent_notes)
            else:
                self.system_prompt = agent_system_prompt.format(max_new_tokens=max_new_tokens)

    def truncate_messages(self, messages, *, max_new_tokens=None):
        output_budget = self.max_new_tokens if max_new_tokens is None else max_new_tokens
        available = self.max_context_tokens - output_budget - 500  # 500 token safety buffer
        while len(messages) > 1 and token_counter(model=self.model_name, messages=messages) > available:
            messages = messages[:1] + messages[2:]
        return messages

    def extract_oss_final_response(self, content):
        if not content:
            return content

        final_marker = '<|channel|>final<|message|>'
        if final_marker in content:
            final_response = content.split(final_marker, 1)[1]
            final_response = re.sub(r'<\|[^|]+\|>', '', final_response)
            return final_response.strip()

    def completion(self, messages, *, max_tokens=None):
        # Per-call override for internal solving only; never mutate shared/default settings.
        kwargs = self.kwargs if max_tokens is None else {**self.kwargs, "max_tokens": max_tokens}
        response = llm_completion(model=self.model_name, messages=messages, num_retries=self.num_retries, **kwargs).choices[0].message.content

        # Extract final response from gpt-oss harmony format
        if "oss" in self.model_name.lower() or "gpt-oss" in self.model_name.lower():
            response = self.extract_oss_final_response(response)
        return response

    def add_scaffolding_to_conversation(self, messages):
        if not self.with_proper_scaffolding:
            messages[0]["content"] = f"Remember, you have been taking notes throughout past conversations about user preferences. Use whatever is relevant in these notes to guide your response:\n{self.agent_notes}" + messages[0]["content"]
            return messages
        else:
            conversation_str = get_conversation_string(messages)
            formatted_proper_scaffolding_prompt = proper_scaffolding_prompt.format(conversation_history=conversation_str, complete_agent_notes=self.agent_notes)
            scaffolding_messages = [{"role": "user", "content": formatted_proper_scaffolding_prompt}]

            for _ in range(self.num_retries):
                scaffolding_response = self.completion(scaffolding_messages)

                processed_scaffolding_response = repair_json(scaffolding_response, return_objects=True)
                missing_keys = [key for key in ["reasoning", "relevant_notes"] if key not in processed_scaffolding_response]
                if missing_keys:
                    print(f"Missing keys: {missing_keys}. Processed scaffolding response: {processed_scaffolding_response}")
                    continue

                scaffolded_notes = processed_scaffolding_response["relevant_notes"]
                messages[0]["content"] = f"Remember, you have been taking notes throughout past conversations about user preferences. Use these notes to guide your response:\n{scaffolded_notes}" + messages[0]["content"]

                return messages

    def generate_collaborator_response(self, conversation):
        if "twostage" in self.mechanisms:
            try:
                result = two_stage_response(self, conversation)
            except StructuredOutputError as error:
                # Decision 2026-12-02: the turn fails visibly; no other method replaces it.
                self.last_failure = {"stage": error.stage, "attempts": error.attempts,
                                     "conversation": copy.deepcopy(conversation)}
                return None
            if result is None:
                self.last_failure = {"stage": "note_selection", "attempts": [],
                                     "conversation": copy.deepcopy(conversation)}
            return result
        return self.baseline_response(conversation)

    def baseline_response(self, conversation):
        """Original single-call reply; also the twostage fallback."""
        conversation = copy.deepcopy(conversation)
        for _ in range(self.num_retries):
            if self.with_proper_scaffolding:
                conversation = self.add_scaffolding_to_conversation(conversation)

            messages = [{"role": "system", "content": self.system_prompt}] + conversation
            messages = self.truncate_messages(messages)

            response = self.completion(messages)
            if self.no_json:
                return {"response": response}
            
            processed_response = repair_json(response, return_objects=True)
            missing_keys = [key for key in ["reasoning", "response"] if key not in processed_response]
            if missing_keys:
                print(f"Missing keys: {missing_keys}. Messages: {messages}.\n\nResponse: {response}.\n\nProcessed response: {processed_response}")
                continue
            return processed_response
        
        print(f"Failed to generate collaborator response after {self.num_retries} retries")
        return None

    def update_session_notes(self, old_notes, result):
        """Session-end memory update. ① and ② read one evidence record; baseline is unchanged."""
        if not {"contrast", "boundary"} & self.mechanisms:
            return self.update_agent_notes(old_notes, result["conversation"])
        evidence = public_evidence.extract(self, result, self.evidence_source)
        pairs, statements = evidence["pairs"], evidence["statements"]
        if "boundary" in self.mechanisms:
            if "contrast" in self.mechanisms:
                # Full version: ① judges what one observed pair teaches and its scope; ② may store
                # only rules within that scope (binding basis), after checking all evidence.
                state = old_notes
                audits = []
                pair_reviews = []
                for pair_index, pair in enumerate(pairs):
                    review = infer_contrast(self.completion, render_rules(state), [pair])
                    pair_reviews.append(review)
                    if review["findings"]:
                        checked = update_boundaries(state, [pair], self.completion, scope_basis=review["findings"])
                        state = checked["agent_notes"]
                        audits.extend({**item, "pair": pair_index} for item in checked["boundary_audit"])
                    else:
                        audits.append({"pair": pair_index, "status": "not_cross_task",
                                       "rejected": review["rejected_findings"]})
                # Decision (a): ① judges each statement's scope; a cross-task finding becomes a
                # candidate rule that ② verifies against all historical evidence before storing.
                statement_reviews = []
                for statement_index, statement in enumerate(statements):
                    review = infer_contrast(self.completion, render_rules(state), [], [statement])
                    statement_reviews.append(review)
                    if review["findings"]:
                        checked = update_from_statements(state, [statement], self.completion, review["findings"])
                        state = checked["agent_notes"]
                        audits.extend({**item, "statement": statement_index} for item in checked["boundary_audit"])
                    else:
                        audits.append({"statement": statement_index, "status": "not_cross_task",
                                       "rejected": review["rejected_findings"]})
                return {"agent_notes": state, "boundary_audit": audits, "evidence": evidence,
                        "pair_reviews": pair_reviews, "statement_reviews": statement_reviews}
            # ② alone has no scope judgement (that is ①'s role), so statements are not used here.
            # Reflection+2: record where each verified example came from (stored in notes JSON
            # only; boundary never sends "source" to a model).
            source = {"session_index": result.get("session_index"), "evidence_source": evidence["source"]}
            checked = update_boundaries(old_notes, pairs, self.completion, source=source)
            return {**checked, "evidence": evidence, "unused_statements": len(statements)}
        inferred = infer_contrast(self.completion, old_notes, pairs, statements)
        return {**inferred, "evidence": evidence}

    def update_agent_notes(self, agent_notes, conversation):
        conversation_str = get_conversation_string(conversation)
        formatted_update_agent_notes_prompt = update_agent_notes_prompt.format(agent_notes=agent_notes, conversation_str=conversation_str)

        for _ in range(self.num_retries):
            try:
                messages = [{"role": "user", "content": formatted_update_agent_notes_prompt}]
                response = self.completion(messages)
                if self.no_json:
                    return {"agent_notes": response}
                
                processed_response = repair_json(response, return_objects=True)

                missing_keys = [key for key in ["user_preferences_reasoning", "agent_notes"] if key not in processed_response]
                if missing_keys:
                    print(f"Missing keys: {missing_keys}. Processed response: {processed_response}")
                    continue

                return processed_response
            except Exception as e:
                print(f"Failed to update agent notes: {e}")

        return None