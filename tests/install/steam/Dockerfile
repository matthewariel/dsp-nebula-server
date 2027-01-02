# The image under test plus two files: a stand-in for Steam's installer, and a curl that hands it out. So a test sees the real
# first start up to Steam's window, without the internet, without an account, and with nothing that could start a game.
ARG IMAGE
FROM alpine:3.23 AS steam
RUN apk add --no-cache mingw-w64-gcc
COPY steam.c /
RUN x86_64-w64-mingw32-gcc -O1 -Wall -Werror -static -mwindows -o /SteamSetup.exe /steam.c

FROM ${IMAGE}
COPY --from=steam /SteamSetup.exe /opt/pretend-steam/SteamSetup.exe
COPY curl /usr/local/bin/curl
