"""app — a FastAPI szerverréteg a core döntési logika fölött.

Ez a réteg ad REST + WebSocket felületet a React kliensnek. Itt él az EGYETLEN
bróker-integráció (broker.py), a kereskedési ciklus háttérfeladatként (engine.py),
és a WebSocket-elosztó (hub.py), ami a friss eseményeket a kliensekhez pusholja.
"""
