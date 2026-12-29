// G4 and G5 by type, not by name: a value is a served code when TypeScript
// says it comes from the generated contract (src/api/schema.ts), whatever the
// field or variable is called. A screen's own words (a dialog's action, a
// filter's value) have types of their own and pass.
import ts from "typescript";

const CODE = /^[A-Z][A-Z0-9_]+$/;
const NULLISH = ts.TypeFlags.Undefined | ts.TypeFlags.Null;
const CONTRACT = /[\\/]src[\\/]api[\\/]schema\.ts$/;

const fromContract = (symbol) =>
  Boolean(symbol?.declarations?.some((declaration) => CONTRACT.test(declaration.getSourceFile().fileName)));

// A field that may be left blank adds "" to its codes; blank is no code, so it is set aside like null.
const blank = (part) => part.flags & NULLISH || (part.isStringLiteral() && part.value === "");

const codesOf = (type) => {
  const parts = (type.isUnion() ? type.types : [type]).filter((part) => !blank(part));
  return parts.length > 0 && parts.every((part) => part.isStringLiteral() && CODE.test(part.value))
    ? parts.map((part) => part.value).sort()
    : null;
};

// Every set of codes the contract declares, by its members, once per program:
// a value typed with one (a parameter, a state hook, a function's result) is
// served, whatever it is called and however it reached the screen.
const contractSets = new WeakMap();
function setsOf(program) {
  if (!contractSets.has(program)) {
    const checker = program.getTypeChecker();
    const sets = new Set();
    const visit = (node) => {
      if (ts.isPropertySignature(node) && node.type) {
        const codes = codesOf(checker.getTypeFromTypeNode(node.type));
        if (codes && codes.length > 1) sets.add(codes.join("|"));
      }
      ts.forEachChild(node, visit);
    };
    const contract = program.getSourceFiles().find((file) => CONTRACT.test(file.fileName));
    if (contract) visit(contract);
    contractSets.set(program, sets);
  }
  return contractSets.get(program);
}

// What a cast or String() leaves of a value: the value itself.
const unwrap = (tsNode) => {
  if (
    ts.isParenthesizedExpression(tsNode) ||
    ts.isNonNullExpression(tsNode) ||
    ts.isAsExpression(tsNode) ||
    ts.isSatisfiesExpression(tsNode) ||
    ts.isTypeAssertionExpression(tsNode)
  ) {
    return unwrap(tsNode.expression);
  }
  if (
    ts.isCallExpression(tsNode) &&
    ts.isIdentifier(tsNode.expression) &&
    tsNode.expression.text === "String" &&
    tsNode.arguments.length === 1
  ) {
    return unwrap(tsNode.arguments[0]);
  }
  return tsNode;
};

const codeLiteral = (node) =>
  (node.type === "Literal" && typeof node.value === "string" && CODE.test(node.value)) ||
  (node.type === "TemplateLiteral" && node.expressions.length === 0 && CODE.test(node.quasis[0].value.cooked ?? ""));

/**
 * Whether a node's value is one of the contract's codes: only ever a code, and
 * read from a contract field, directly (`x.status`), through a destructured
 * name (`const { status } = x`) or a name it was copied into (`const s = x.status`),
 * or declared with one of the contract's sets of codes.
 */
function servedCheck(context) {
  const services = context.sourceCode.parserServices;
  const checker = services.program.getTypeChecker();
  const sets = setsOf(services.program);
  const onlyCodes = (tsNode) => codesOf(checker.getTypeAtLocation(tsNode)) !== null;
  // The type a value was declared with, not what a comparison before it narrowed it to.
  // Declared with the contract's codes, or written down as some of them (a prop typed
  // Exclude<Status, "CANCELLED">). A value whose type was only inferred from the
  // screen's own list of codes is the screen's.
  // The symbol a value was declared as: a name, or the field it reads (props.status,
  // or `status` destructured from props), so a field's written type is found.
  const declaredSymbol = (tsNode) => {
    if (ts.isPropertyAccessExpression(tsNode)) return checker.getSymbolAtLocation(tsNode.name);
    if (!ts.isIdentifier(tsNode)) return undefined;
    const symbol = checker.getSymbolAtLocation(tsNode);
    const declaration = symbol?.valueDeclaration;
    if (declaration && ts.isBindingElement(declaration)) {
      const name = (declaration.propertyName ?? declaration.name).getText();
      return checker.getPropertyOfType(checker.getTypeAtLocation(declaration.parent), name) ?? symbol;
    }
    return symbol;
  };
  const declaredServed = (tsNode) => {
    const symbol = declaredSymbol(tsNode);
    const codes = codesOf(
      symbol?.valueDeclaration ? checker.getTypeOfSymbol(symbol) : checker.getTypeAtLocation(tsNode),
    );
    if (!codes) return false;
    if (sets.has(codes.join("|"))) return true;
    return codes.length > 1 && written(symbol?.valueDeclaration) && within(codes);
  };
  const written = (declaration) => {
    for (let node = declaration; node; node = node.parent) {
      if (ts.isParameter(node) || ts.isVariableDeclaration(node) || ts.isPropertySignature(node))
        return Boolean(node.type);
    }
    return false;
  };
  const within = (codes) => [...sets].some((set) => codes.every((value) => set.split("|").includes(value)));
  // A list of codes the code base wrote: ["OPEN", "LOCKED"], new Set([...]), or a name, here or imported, holding one.
  const writtenCodes = (tsNode, seen = new Set()) => {
    tsNode = unwrap(tsNode);
    if (seen.has(tsNode)) return false;
    seen.add(tsNode);
    if (ts.isArrayLiteralExpression(tsNode)) {
      return tsNode.elements.some((e) => ts.isStringLiteralLike(e) && CODE.test(e.text));
    }
    if (ts.isNewExpression(tsNode) && ts.isIdentifier(tsNode.expression) && tsNode.expression.text === "Set") {
      return Boolean(tsNode.arguments?.[0]) && writtenCodes(tsNode.arguments[0], seen);
    }
    if (!ts.isIdentifier(tsNode)) return false;
    let symbol = checker.getSymbolAtLocation(tsNode);
    if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
    const declaration = symbol?.valueDeclaration;
    return Boolean(
      declaration &&
      ts.isVariableDeclaration(declaration) &&
      declaration.initializer &&
      writtenCodes(declaration.initializer, seen),
    );
  };
  // Where a TypeScript expression's value was read from, followed through local names.
  const readFromContract = (tsNode, seen = new Set()) => {
    tsNode = unwrap(tsNode);
    if (seen.has(tsNode)) return false;
    seen.add(tsNode);
    if (ts.isPropertyAccessExpression(tsNode) || ts.isElementAccessExpression(tsNode)) {
      return fromContract(
        checker.getSymbolAtLocation(ts.isPropertyAccessExpression(tsNode) ? tsNode.name : tsNode.argumentExpression),
      );
    }
    if (!ts.isIdentifier(tsNode)) return false;
    const declaration = checker.getSymbolAtLocation(tsNode)?.valueDeclaration;
    if (!declaration) return false;
    if (ts.isVariableDeclaration(declaration) && declaration.initializer && ts.isIdentifier(declaration.name)) {
      return readFromContract(declaration.initializer, seen);
    }
    if (ts.isBindingElement(declaration)) {
      const name = (declaration.propertyName ?? declaration.name).getText();
      const source = checker.getTypeAtLocation(declaration.parent);
      return fromContract(checker.getPropertyOfType(source, name));
    }
    return false;
  };
  // The codes a list holds, by its type: an array, tuple or Set, and a Map's keys when
  // asked with .has (a Map's values are what it shows), wherever it was made.
  const elementsOf = (type, keys) => {
    if (checker.isArrayType(type) || checker.isTupleType(type)) return checker.getTypeArguments(type);
    if (["Set", "ReadonlySet", ...(keys ? ["Map", "ReadonlyMap"] : [])].includes(type.symbol?.name)) {
      return checker.getTypeArguments(type).slice(0, 1);
    }
    const indexed = checker.getIndexTypeOfType(type, ts.IndexKind.Number);
    return indexed ? [indexed] : [];
  };
  const elementCodes = (node, keys = false) => {
    const type = checker.getNonNullableType(checker.getTypeAtLocation(services.esTreeNodeToTSNodeMap.get(node)));
    const elements = (type.isUnion() ? type.types : [type]).flatMap((part) => elementsOf(part, keys));
    if (elements.length === 0) return null;
    const codes = elements.map(codesOf);
    return codes.every(Boolean) ? [...new Set(codes.flat())].sort() : null;
  };
  // A code the screen wrote: "OPEN", or a name or parameter holding its own codes (const OPEN = "OPEN").
  const code = (node) => {
    if (node.type === "ChainExpression") return code(node.expression);
    if (codeLiteral(node)) return true;
    if (!["Identifier", "MemberExpression"].includes(node.type)) return false;
    return codesOf(checker.getTypeAtLocation(services.esTreeNodeToTSNodeMap.get(node))) !== null && !served(node);
  };
  const served = (node) => {
    const tsNode = unwrap(services.esTreeNodeToTSNodeMap.get(node.type === "ChainExpression" ? node.expression : node));
    // The symbol lookup first: most values a screen shows are its own, and are passed over without a type.
    return (readFromContract(tsNode) && onlyCodes(tsNode)) || declaredServed(tsNode);
  };
  served.code = code;
  served.isText = (node) =>
    Boolean(
      checker.getNonNullableType(checker.getTypeAtLocation(services.esTreeNodeToTSNodeMap.get(node))).flags &
      ts.TypeFlags.StringLike,
    );
  served.isFunction = (node) =>
    checker.getTypeAtLocation(services.esTreeNodeToTSNodeMap.get(node)).getCallSignatures().length > 0;
  served.written = (node) => writtenCodes(services.esTreeNodeToTSNodeMap.get(node));
  served.list = (node) => elementCodes(node, true) !== null;
  served.servedList = (node, keys = false) => sets.has(elementCodes(node, keys)?.join("|"));
  return served;
}

const askTheServer = {
  meta: {
    type: "problem",
    schema: [],
    messages: {
      ask: "A rule is a served field (can_*); a display fact is a helper in src/statusFacts.ts.",
    },
  },
  create(context) {
    const served = servedCheck(context);
    const report = (node) => context.report({ node, messageId: "ask" });
    return {
      BinaryExpression(node) {
        if (!["===", "!==", "==", "!="].includes(node.operator)) return;
        if ((served.code(node.right) && served(node.left)) || (served.code(node.left) && served(node.right))) {
          report(node);
        }
      },
      SwitchStatement(node) {
        if (node.cases.some((c) => c.test && served.code(c.test)) && served(node.discriminant)) report(node);
      },
      // ["OPEN", "LOCKED"].includes(x.status), OPEN_STATES.has(x.status) and the like.
      CallExpression(node) {
        const callee = node.callee;
        if (
          callee.type === "MemberExpression" &&
          callee.property.type === "Identifier" &&
          ["includes", "has", "indexOf"].includes(callee.property.name) &&
          node.arguments[0] &&
          // A list of codes asked about a served value. A served list asked about a code
          // (check.decisions.includes("RANK")) is the server's answer, which actions it allows, and passes.
          (served.written(callee.object) || (served.list(callee.object) && !served.servedList(callee.object, true))) &&
          served(node.arguments[0])
        ) {
          report(node);
        }
      },
    };
  },
};

// What a function written in place returns: its arrow body, or each return's value.
function returned(fn) {
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const found = [];
  const visit = (node) => {
    if (
      !node ||
      typeof node.type !== "string" ||
      node.type.endsWith("FunctionExpression") ||
      node.type === "FunctionDeclaration"
    ) {
      return;
    }
    if (node.type === "ReturnStatement" && node.argument) found.push(node.argument);
    for (const [key, value] of Object.entries(node)) {
      if (key === "parent") continue;
      for (const child of Array.isArray(value) ? value : [value]) {
        if (child && typeof child === "object") visit(child);
      }
    }
  };
  fn.body.body.forEach(visit);
  return found;
}

const showWords = {
  meta: {
    type: "problem",
    schema: [],
    messages: { display: "Show the *_display label, not the code." },
  },
  create(context) {
    const served = servedCheck(context);
    // A code turned into text by any chain of calls: x.status.split("_").join(" ").
    const reshaped = (expression) => {
      if (expression.type === "ChainExpression") return reshaped(expression.expression);
      if (shown(expression) || served.servedList(expression)) return true;
      if (expression.type !== "CallExpression" || expression.callee.type !== "MemberExpression") return false;
      // map, flatMap and reduce make new values: they are codes only if the function
      // written here returns one; a named function (decisionLabel) gives words. Other
      // calls (filter, sort, slice) keep the values they were given.
      const functions = expression.arguments.filter(served.isFunction);
      const method = expression.callee.property.type === "Identifier" ? expression.callee.property.name : "";
      if (["map", "flatMap", "reduce"].includes(method) && functions.length > 0) {
        return functions.some((fn) => fn.type.endsWith("FunctionExpression") && returned(fn).some(reshaped));
      }
      return reshaped(expression.callee.object);
    };
    // Text built first and shown by name: const t = `Now ${x.status}`; <p>{t}</p>.
    const followed = new Set();
    const builtText = (identifier) => {
      for (let scope = context.sourceCode.getScope(identifier); scope; scope = scope.upper) {
        const variable = scope.set.get(identifier.name);
        if (!variable) continue;
        const init = variable.defs[0]?.type === "Variable" ? variable.defs[0].node.init : null;
        if (!init || followed.has(init) || init.type === "Identifier" || init.type === "MemberExpression") return false;
        followed.add(init);
        return shown(init);
      }
      return false;
    };
    const shown = (expression) => {
      if (expression.type === "ChainExpression") return shown(expression.expression);
      if (expression.type === "Identifier" && builtText(expression)) return true;
      if (expression.type === "TemplateLiteral") return expression.expressions.some(shown);
      if (expression.type === "BinaryExpression" && expression.operator === "+") {
        return shown(expression.left) || shown(expression.right);
      }
      if (expression.type === "ConditionalExpression")
        return shown(expression.consequent) || shown(expression.alternate);
      // With && the left side is only tested; with || and ?? either side may be shown.
      if (expression.type === "LogicalExpression") {
        return shown(expression.right) || (expression.operator !== "&&" && shown(expression.left));
      }
      if (expression.type === "ArrayExpression")
        return expression.elements.some((element) => element && shown(element));
      // x.status.toLowerCase(), codes.join(", "): a code turned into text is still a code.
      if (
        expression.type === "CallExpression" &&
        expression.callee.type === "MemberExpression" &&
        served.isText(expression)
      ) {
        return reshaped(expression.callee.object);
      }
      // A list of codes as children: React writes them out one after another.
      return expression.type !== "JSXEmptyExpression" && (served(expression) || served.servedList(expression));
    };
    return {
      JSXExpressionContainer(node) {
        const parent = node.parent.type;
        if ((parent === "JSXElement" || parent === "JSXFragment") && shown(node.expression)) {
          context.report({ node, messageId: "display" });
        }
      },
    };
  },
};

export default { rules: { "ask-the-server": askTheServer, "show-words": showWords } };
