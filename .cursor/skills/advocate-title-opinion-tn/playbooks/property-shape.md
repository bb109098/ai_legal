# Property shape (Engine C / pack — not the LLM)

Classification is done in Python and passed as `property_shape`:

| Flag | When (signals already in engines) | Playbook |
|------|-----------------------------------|----------|
| `apartment_uds` | Flat + UDS / SBA / FLAT_APARTMENT | apartment-formation.md |
| `layout_plot` | Layout plot patterns / plot no + parent survey | generic layout narration (conservative) |
| `rural_ryotwari` | Agricultural / FMB-style signals | generic rural narration |
| `mixed_or_unclassified` | Unclear | Say so; conservative generic structure |

The skill never re-classifies. It only selects narrative tone from this flag.
