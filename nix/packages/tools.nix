# System tools and utilities
{ pkgs }:

let
  pythonEnv = pkgs.python3.withPackages (ps: [
    ps.cryptography
    ps.pyjwt
    ps.secretstorage
    ps.dbus-python
  ]);
in
with pkgs; [
  brightnessctl
  curl
  ddcutil
  fontconfig
  glib
  grim
  imagemagick
  jq

  libnotify
  matugen
  pythonEnv
  power-profiles-daemon
  slurp
  sqlite
  upower
  wl-clip-persist
  wl-clipboard
  wlsunset
  wtype
  ydotool
  at-spi2-core
  xdg-utils
  zbar
  zenity
  inetutils
  adw-gtk3

   # Fingerprint authentication
   fprintd
   pam
  ]
