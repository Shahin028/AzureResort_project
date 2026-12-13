const path = require("path");
const { getDefaultConfig } = require("expo/metro-config");

const projectRoot = __dirname;
const appsRoot = path.resolve(projectRoot, "..");
const staffNodeModules = path.resolve(projectRoot, "node_modules");

const config = getDefaultConfig(projectRoot);

config.watchFolders = [appsRoot];
config.resolver.nodeModulesPaths = [staffNodeModules];
config.resolver.extraNodeModules = new Proxy(
  {},
  {
    get: (_target, name) => {
      const pkg = String(name);
      if (pkg.includes("..") || path.isAbsolute(pkg)) {
        throw new Error(`Invalid module name: ${pkg}`);
      }
      // nosemgrep: javascript.lang.security.audit.path-traversal.path-join-resolve-traversal.path-join-resolve-traversal
      return path.join(staffNodeModules, pkg);
    },
  },
);

module.exports = config;
