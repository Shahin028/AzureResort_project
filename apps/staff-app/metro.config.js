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
    get: (_target, name) => path.join(staffNodeModules, String(name)),
  },
);

module.exports = config;
