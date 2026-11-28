# simtouch: the python package and command
# seatshim: lib/simtouch-seatshim.so, preloaded into a test compositor to read the isolated seat
{ pkgs ? import <nixpkgs> { } }:
let
  inherit (pkgs) lib python3Packages;
  project = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project;
in
{
  simtouch = python3Packages.buildPythonPackage {
    pname = project.name;
    inherit (project) version;
    pyproject = true;

    # the package carries isolation/72-simtouch.rules through a link in src/
    src = lib.fileset.toSource {
      root = ./.;
      fileset = lib.fileset.unions [ ./pyproject.toml ./README.md ./LICENSE ./src ./isolation ];
    };

    build-system = [ python3Packages.setuptools ];
    dependencies = [ python3Packages.evdev ];
    pythonImportsCheck = [ "simtouch" ];

    meta = {
      description = project.description;
      license = lib.licenses.mit;
      mainProgram = "simtouch";
      platforms = lib.platforms.linux;
    };
  };

  seatshim = pkgs.runCommandCC "simtouch-seatshim" { } ''
    mkdir -p $out/lib
    $CC -Wall -shared -fPIC -o $out/lib/simtouch-seatshim.so ${./isolation/seatshim.c} -ldl
  '';
}
