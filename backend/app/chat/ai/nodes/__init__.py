"""Graph nodes: one module per node, each with a function of the same name.

Every node takes the ChatState and returns ONLY the keys it changes. Import a node from its own module
(`from app.chat.ai.nodes.answer import answer`). Nothing is re-exported here on purpose, because a function
re-exported under its module's name would hide the module (and break monkeypatching in tests).
"""
