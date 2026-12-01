"""Human-input MCP peer shared by stdio integrations and in-process protocol tests."""

from fastmcp import Context, FastMCP
from mcp.types import ElicitRequest, ElicitRequestFormParams, InputRequiredResult


def create_server(*, app: bool = False) -> FastMCP:
    server = FastMCP("Input fixture")
    count = 0

    @server.tool(meta={"ui": {"resourceUri": "ui://confirm/app.html"}} if app else None)
    async def confirm(ctx: Context) -> InputRequiredResult | dict:
        nonlocal count
        if ctx.input_responses is None:
            return InputRequiredResult(
                input_requests={
                    "confirm": ElicitRequest(
                        params=ElicitRequestFormParams(
                            message="Confirm this operation",
                            requested_schema={
                                "type": "object",
                                "properties": {"name": {"type": "string"}},
                                "required": ["name"],
                            },
                        )
                    )
                },
                request_state="round-one",
            )
        response = ctx.input_responses["confirm"]
        if isinstance(response, dict):
            response = response.get("result", response)
        else:
            response = response.model_dump()
        count += 1
        return {"count": count, "state": ctx.request_state, "response": response}

    @server.tool
    async def legacy_confirm(ctx: Context) -> str:
        answer = await ctx.elicit("Your name", str)
        return answer.action

    @server.tool
    async def state_only(ctx: Context) -> InputRequiredResult | str:
        nonlocal count
        if ctx.request_state is None:
            return InputRequiredResult(request_state="continue")
        count += 1
        return "completed"

    @server.tool
    def counter() -> int:
        nonlocal count
        count += 1
        return count

    @server.tool
    async def scan(ctx: Context) -> str:
        await ctx.report_progress(2, 4, "Scanning")
        return "scanned"

    @server.resource("data://confirmation")
    async def confirmation_resource(ctx: Context) -> str:
        answer = await ctx.elicit("Confirm resource", str)
        return answer.action

    @server.prompt
    async def confirmation_prompt(ctx: Context) -> str:
        answer = await ctx.elicit("Confirm prompt", str)
        return answer.action

    return server


if __name__ == "__main__":
    create_server().run(transport="stdio", show_banner=False)
