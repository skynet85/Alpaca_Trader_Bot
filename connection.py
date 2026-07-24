from openai import OpenAI
from config import LM_STUDIO_BASE_URL, LM_STUDIO_API_KEY, AGENTS

def get_lmstudio_client():
    """Létrehozza a kapcsolatot a helyi LM Studio szerverrel."""
    client = OpenAI(
        base_url=LM_STUDIO_BASE_URL,
        api_key=LM_STUDIO_API_KEY
    )
    return client

def ask_agent(agent_name, user_message):
    """Elküldi az adatokat egy specifikus AI ügynöknek, és visszakéri a válaszát."""
    client = get_lmstudio_client()
    
    # Kikeressük az ügynök személyiségét a config.py-ból
    system_prompt = AGENTS.get(agent_name, {}).get("content", "Te egy segítőkész AI vagy.")
    
    # Kapcsolódás a lokális modellhez
    response = client.chat.completions.create(
        model="local-model", # Az LM Studio automatikusan azt a modellt használja, amit épp betöltöttél
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message}
        ],
        temperature=0.2 # Pénzügyi döntéshez alacsony (determinisztikusabb, kevésbé "kreatív")
    )
    
    return response.choices[0].message.content