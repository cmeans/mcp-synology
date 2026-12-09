<!-- Sent before LOCAL PATHS when a tool that reads or writes local files is enabled (#169).
  Template variables: {platform}, {home_dir}. -->
LOCAL MACHINE:
This MCP server runs on the user's {platform} machine.
Home directory: {home_dir}
Local paths in tool calls refer to this machine's local filesystem.
A local path shown in quotes (in a reply, these instructions or a tool's description) is
quoted to show its exact characters: pass what's inside the quotes, each escape (\t, \u200b, \\)
standing for the one character it names.
To use a local path in a shell command, put it in single quotes: inside double quotes a shell
still runs $(...) and backticks, and part of a downloaded file's name came from the NAS.
