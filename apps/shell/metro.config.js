const path = require("path");
const { getDefaultConfig } = require("expo/metro-config");

const projectRoot = __dirname;
const appsRoot = path.resolve(projectRoot, "..");
const shellNodeModules = path.resolve(projectRoot, "node_modules");

const config = getDefaultConfig(projectRoot);

// Allow Metro to watch and bundle sibling micro-frontends under /apps
config.watchFolders = [appsRoot];
config.resolver.nodeModulesPaths = [shellNodeModules];
config.resolver.extraNodeModules = new Proxy(
  {},
  {
    get: (_target, name) => {
      const pkg = String(name);
      if (pkg.includes("..") || path.isAbsolute(pkg)) {
        throw new Error(`Invalid module name: ${pkg}`);
      }
      // nosemgrep: javascript.lang.security.audit.path-traversal.path-join-resolve-traversal.path-join-resolve-traversal
      return path.join(shellNodeModules, pkg);
    },
  },
);

module.exports = config;
