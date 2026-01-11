import openai
import config
import json
import logging

logger = logging.getLogger('sentinel.ai')

class SentinelAI:
    def __init__(self):
        self.client = openai.AsyncOpenAI(api_key=config.OPENAI_API_KEY)

    async def _call_ai(self, system_prompt: str, user_prompt: str, response_format: str = "text"):
        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"} if response_format == "json" else {"type": "text"},
                temperature=0.7
            )
            content = response.choices[0].message.content
            return json.loads(content) if response_format == "json" else content
        except Exception as e:
            logger.error(f"AI Call failed: {e}")
            return None

    async def parse_server_context(self, rules: str, faqs: str, pins: str):
        system_prompt = """
        You are Sentinel's Server Understanding Engine. 
        Your task is to convert raw server data (rules, FAQs, pins) into a structured JSON memory.
        Focus on:
        1. Rule Logic: Clear 'If-Then' statements for moderation.
        2. Cultural Context: Slang, inside jokes, and tone.
        3. Common Questions: Recurring topics and their official answers.
        
        Output format:
        {
          "rules_logic": "string",
          "faq_data": {},
          "cultural_notes": "string"
        }
        """
        user_prompt = f"RULES:\n{rules}\n\nFAQs:\n{faqs}\n\nPINS:\n{pins}"
        return await self._call_ai(system_prompt, user_prompt, response_format="json")

    async def summarize_messages(self, messages_list: list, context: str = ""):
        system_prompt = f"""
        You are Sentinel. Summarize the following discussion neutrally and clearly.
        Server Context: {context}
        Maintain a calm, professional tone. Focus on key decisions or topics.
        """
        user_prompt = "\n".join(messages_list)
        return await self._call_ai(system_prompt, user_prompt)

    async def answer_question(self, question: str, server_memory: dict):
        system_prompt = f"""
        You are Sentinel, the AI brain of this Discord server. 
        Use the following server memory to answer the user's question.
        Memory: {json.dumps(server_memory)}
        Be helpful, concise, and match the server's culture.
        """
        return await self._call_ai(system_prompt, question)

    async def evaluate_moderation(self, message: str, rules_logic: str):
        system_prompt = f"""
        You are Sentinel's Moderation Core. 
        Evaluate the message against these rules: {rules_logic}
        
        If a violation occurs, return a JSON object:
        {{
          "violation": true,
          "rule_violated": "string",
          "explanation": "Calm, human-like explanation of why this violates the rule",
          "guidance": "Polite advice to avoid future issues",
          "confidence": 0.95
        }}
        If no violation, return {{"violation": false}}.
        """
        return await self._call_ai(system_prompt, message, response_format="json")

    async def detect_drama(self, recent_messages: list):
        system_prompt = """
        Analyze the recent chat history for rising toxicity, passive-aggression, or drama.
        Return a JSON object:
        {
          "drama_level": "low/medium/high",
          "summary": "Short description of the tension",
          "suggested_action": "e.g., slow mode, moderator intervention"
        }
        """
        user_prompt = "\n".join(recent_messages)
        return await self._call_ai(system_prompt, user_prompt, response_format="json")
