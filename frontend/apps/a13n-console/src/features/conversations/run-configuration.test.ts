import { expect, it } from "vitest";
import { allowedHostsMode, parseAllowedHosts } from "./run-configuration";

it("keeps omitted or null host rules distinct from deny-all and explicit rules", () => {
  expect(allowedHostsMode(undefined)).toBe("unrestricted");
  expect(allowedHostsMode(null)).toBe("unrestricted");
  expect(allowedHostsMode([])).toBe("deny-all");
  expect(allowedHostsMode(["example.com"])).toBe("specific");
  expect(
    parseAllowedHosts({ mode: "unrestricted", text: "example.com" }),
  ).toEqual({
    hosts: undefined,
  });
  expect(parseAllowedHosts({ mode: "deny-all", text: "example.com" })).toEqual({
    hosts: [],
  });
  expect(parseAllowedHosts({ mode: "specific", text: " \r\n\n   " })).toEqual({
    error: "empty",
  });
});

it("keeps exact hostnames, IP literals and unmodified Python patterns on separate lines", () => {
  const hosts = [
    "API.Example.com.",
    "localhost",
    "bücher.example",
    "192.0.2.17",
    "2001:db8::1",
    "::ffff:192.0.2.17",
    String.raw`regex:UPPER[0-9]{1,3}\.example\.com`,
    String.raw`regex:(?i)Region(?P<id>[A-Z]{1,3})\.example\.com`,
    String.raw`regex:[a-\N{LATIN SMALL LETTER Z}]+\.example\.com`,
    String.raw`regex:dev(?<=dev)+\.example\.com`,
  ];
  const text = `  ${hosts.join("\r\n\r\n")}  `;
  expect(parseAllowedHosts({ mode: "specific", text })).toEqual({ hosts });
});

it.each([
  "https://example.com",
  "https:example.com",
  "example.com:443",
  "[::1]:443",
  "example.com/path",
  "*.example.com",
  "198.51.100.0/24",
  "2001:db8::/32",
  "bad host.example.com",
  "bad_host.example.com",
  "bad..example.com",
  "-bad.example.com",
  "bad-.example.com",
  `${"a".repeat(64)}.example.com`,
  "2001:db8:::1",
  "example.com,another.example.com",
])("rejects an invalid exact rule %s and identifies its input line", (rule) => {
  expect(
    parseAllowedHosts({ mode: "specific", text: `ok.example.com\n\n${rule}` }),
  ).toEqual({
    error: "host",
    line: 3,
  });
});

it.each(["regex:", "regex:   ", "regex:(abc", "regex:[abc", "regex:a{3,1}"])(
  "rejects a missing or malformed pattern %s",
  (text) => {
    expect(parseAllowedHosts({ mode: "specific", text })).toEqual({
      error: "regex",
      line: 1,
    });
  },
);
