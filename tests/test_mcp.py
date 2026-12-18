import unittest

from turkwise_ai_gateway.mcp_bridge import create_mcp


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_tools_are_registered(self):
        bridge = create_mcp()
        tools = await bridge.list_tools()
        self.assertEqual({tool.name for tool in tools}, {"ask_chat", "list_models"})


if __name__ == "__main__":
    unittest.main()
