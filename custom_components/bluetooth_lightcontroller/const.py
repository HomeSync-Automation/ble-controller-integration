"""Configuration keys and light controls."""

DOMAIN = "bluetooth_lightcontroller"
CONF_MESH_NAME = "mesh_name"
CONF_PASSWORD = "password"
CONF_NODES = "nodes"
DEFAULT_NODES = (9, 10, 11)

EFFECTS = {
    "Combinatie": 0xF0,
    "Golven": 0xF1,
    "Opeenvolgend": 0xF2,
    "Langzaam gloeien": 0xF3,
    "Achtervolgend knipperen": 0xF4,
    "Langzaam vervagen": 0xF5,
    "Twinkelen": 0xF6,
    "Continu aan": 0xF7,
}
