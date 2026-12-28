"""HSE AI: a separate module of the portal. It reads only the "UAE NETKOM HSE PROGRAM" WhatsApp group (through
its own linked device, hse_watcher/), finds every worker in a photo, recognises them from HSE's own worker list
(imported from user-data/), and checks their PPE: helmet, safety jacket, blue shirt and safety shoes.

It has its own database (data/hse/hse.db), its own pages (/hse/...) and its own API (/api/hse/...). It shares only
the pretrained detectors with the attendance portal; it never reads or changes Rehnuma's data.
"""
