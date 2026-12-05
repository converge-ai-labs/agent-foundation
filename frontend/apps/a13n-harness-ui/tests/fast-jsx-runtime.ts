// Production-shape React 19 JSX factory for Vitest unit tests.
// Keeps React and React DOM in development mode (so act() and dev checks work)
// while skipping per-element Object.freeze, Object.defineProperty, and
// Error("react-stack-top-frame") allocations in react-jsx-dev-runtime.

const REACT_ELEMENT_TYPE = Symbol.for("react.transitional.element");
export const Fragment = Symbol.for("react.fragment");
const validatedStore = { validated: 1 };

function createElement(
  type: unknown,
  config: Record<string, unknown>,
  maybeKey?: unknown,
) {
  let key: string | null = null;
  if (maybeKey !== undefined) key = "" + maybeKey;
  if (config.key !== undefined) key = "" + config.key;
  let props: Record<string, unknown>;
  if ("key" in config) {
    props = {};
    for (const propName in config) {
      if (propName !== "key") props[propName] = config[propName];
    }
  } else {
    props = config;
  }
  const ref = props.ref;
  return {
    $$typeof: REACT_ELEMENT_TYPE,
    type,
    key,
    ref: ref !== undefined ? ref : null,
    props,
    _store: validatedStore,
  };
}

export const jsx = createElement;
export const jsxs = createElement;
export const jsxDEV = createElement;

export default { Fragment, jsx, jsxs, jsxDEV };
