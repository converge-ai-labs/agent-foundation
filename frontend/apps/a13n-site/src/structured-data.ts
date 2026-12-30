import { ORIGIN } from "../blog/identity.ts";

export const publisher = {
  "@type": "Organization",
  "@id": `${ORIGIN}/#organization`,
  name: "Converge AI Labs",
  url: "https://github.com/converge-ai-labs",
};

export const publisherRef = { "@id": publisher["@id"] };

export const project = {
  "@type": "SoftwareSourceCode",
  "@id": `${ORIGIN}/#project`,
  name: "a13n",
  alternateName: "Agent Foundation",
  url: `${ORIGIN}/`,
  codeRepository: "https://github.com/converge-ai-labs/agent-foundation",
  creator: publisherRef,
};

export const projectRef = { "@id": project["@id"] };
