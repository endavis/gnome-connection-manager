PKG_NAME=gnome-connection-manager
PKG_DESCRIPTION="Tabbed SSH, telnet and local shell manager with RDP, VNC, web and command hosts"
PKG_VERSION=2.3.0
PKG_MAINTAINER="Eric Davis <endavis@gmail.com>"
PKG_ARCH=all
PKG_ARCH_RPM=noarch
PKG_DEB=${PKG_NAME}_${PKG_VERSION}_${PKG_ARCH}.deb
PKG_RPM=${PKG_NAME}-${PKG_VERSION}.${PKG_ARCH_RPM}.rpm
TMPINSTALLDIR=/tmp/$(PKG_NAME)-fpm-install
DATADIR=$(TMPINSTALLDIR)/usr/share/$(PKG_NAME)
FPM_OPTS=-s dir -n $(PKG_NAME) -v $(PKG_VERSION) -C $(TMPINSTALLDIR) \
	--maintainer $(PKG_MAINTAINER) \
	--description $(PKG_DESCRIPTION) \
	-a $(PKG_ARCH) --license GPLv3 --category net

.PHONY: all deb rpm install translate clean

all: deb rpm

# Compile .po -> .mo translation files. A second implementation of what `doit
# translate` does -- _compile_catalogs in tools/doit/gcm.py -- deliberately, because
# packaging runs where uv and the dev extras are not installed and doit is one of
# them. It is not the same code: that one is Python, this one is shell. What the two
# must keep in common is the layout, so a new locale stays one file to add rather
# than two, the msgfmt fallback to tools/build_mo.py, and failing rather than
# reporting success over an empty list (#101). Change one, change the other.
translate:
	@set -e; \
	count=0; \
	for po in lang/*.po; do \
		[ -e "$$po" ] || continue; \
		lang=$$(basename "$$po" .po | cut -d_ -f1); \
		mo="lang/$$lang/LC_MESSAGES/gcm-lang.mo"; \
		mkdir -p "$$(dirname "$$mo")"; \
		if command -v msgfmt >/dev/null 2>&1; then \
			msgfmt -o "$$mo" "$$po"; \
		else \
			python3 tools/build_mo.py "$$po" "$$mo" >/dev/null; \
		fi; \
		count=$$((count + 1)); \
	done; \
	if [ "$$count" -eq 0 ]; then \
		echo "no .po files in lang/ -- nothing was compiled" >&2; \
		exit 1; \
	fi; \
	echo "Translations compiled ($$count)"

# Stage all files into TMPINSTALLDIR
install: translate
	rm -rf $(TMPINSTALLDIR)

	# The Python package, in a folder of GCM's own: no folder is on the path of every
	# distribution's Python, and Fedora's does not look in Debian's (#563). pip puts the
	# commands of pyproject.toml beside it, and tools/packaged_command.py takes their place,
	# since they must add the folder to the path. python3-pyaes comes from the distribution.
	pip3 install --no-deps --target=$(DATADIR)/python .
	rm -rf $(DATADIR)/python/bin
	mkdir -p $(TMPINSTALLDIR)/usr/bin
	for command in gnome-connection-manager gcm gnome-connection-manager-gui; do \
		install -m 755 tools/packaged_command.py $(TMPINSTALLDIR)/usr/bin/$$command || exit 1; \
	done

	# Data files: Glade UI, expect script, icon, stylesheet
	mkdir -p $(DATADIR)/ui
	mkdir -p $(DATADIR)/scripts
	cp data/ui/gnome-connection-manager.glade $(DATADIR)/ui/
	cp data/ui/donate.gif $(DATADIR)/ui/
	cp data/ui/icon.png $(DATADIR)/ui/
	cp data/scripts/ssh.expect $(DATADIR)/scripts/
	chmod +x $(DATADIR)/scripts/ssh.expect
	cp data/scripts/gcm-askpass $(DATADIR)/scripts/
	chmod +x $(DATADIR)/scripts/gcm-askpass
	cp data/scripts/gcm-winsize $(DATADIR)/scripts/
	chmod +x $(DATADIR)/scripts/gcm-winsize
	cp data/icon.png $(DATADIR)/
	cp data/style.css $(DATADIR)/

	# Translations
	cp -r lang $(DATADIR)/

	# Desktop integration
	mkdir -p $(TMPINSTALLDIR)/usr/share/applications
	cp gnome-connection-manager.desktop $(TMPINSTALLDIR)/usr/share/applications/

	# App icon for desktop environments
	mkdir -p $(TMPINSTALLDIR)/usr/share/pixmaps
	cp data/icon.png $(TMPINSTALLDIR)/usr/share/pixmaps/$(PKG_NAME).png

# Build the .deb package using fpm. install.sh reads its packages from this recipe: it
# installs the depends (-d) and recommends, and asks whether to install the suggests. An
# alternative is one quoted word, `'a|b'`, as install.sh reads a word at a time: fpm
# writes it as given, and dpkg and apt read it as `a | b`. tools/packages.py reads the
# recipe too (#273). Both packages require the Python that pyproject.toml's requires-python
# names, as one quoted word, and tests/test_packages.py holds them to it (#564).
# The ssh client is recommended, not required: GCM starts without one, and no kind of host
# but SSH runs ssh, so a machine that has no use for SSH hosts need not carry it (#626).
#
# No maintainer script: dpkg's desktop-file-utils trigger updates the desktop database for
# a file in /usr/share/applications. The postinst that ran xdg-desktop-menu left the
# package half-configured without xdg-utils, which is only suggested here, and without
# /usr/share/desktop-directories, and put a second, unowned copy of the entry in
# /usr/local/share/applications where that existed (#273).
deb: install
	rm -f $(PKG_DEB)
	fpm -t deb -p $(PKG_DEB) $(FPM_OPTS) \
		-d 'python3 >= 3.12' \
		-d python3-gi \
		-d python3-gi-cairo \
		-d gir1.2-gtk-3.0 \
		-d gir1.2-vte-2.91 \
		-d expect \
		-d python3-pyaes \
		--deb-recommends gir1.2-gtk-vnc-2.0 \
		--deb-recommends openssh-client \
		--deb-suggests 'freerdp3-x11|freerdp2-x11' \
		--deb-suggests xdg-utils \
		--deb-suggests sshfs \
		--deb-suggests nautilus \
		--deb-suggests gvfs-backends \
		--deb-priority optional \
		usr
	@echo "\033[92mOK: $(PKG_DEB)\033[0m"

# Build the .rpm package using fpm (Fedora). Fedora's names for the .deb's packages, which
# a release installs on Fedora 44 and 45: python3-gobject holds the cairo integration,
# gobject-introspection the cairo typelib that GTK's needs, freerdp installs FreeRDP 3 as
# xfreerdp, and gvfs holds the sftp backend.
# fpm has no option for weak dependencies, so they are spec tags. As for the .deb, no
# script: desktop-file-utils' file trigger updates the desktop database (#273).
rpm: install
	rm -f $(PKG_RPM)
	fpm -t rpm -p $(PKG_RPM) $(FPM_OPTS) \
		-a $(PKG_ARCH_RPM) \
		-d 'python3 >= 3.12' \
		-d python3-gobject \
		-d gtk3 \
		-d gobject-introspection \
		-d vte291 \
		-d expect \
		-d python3-pyaes \
		--rpm-tag 'Recommends: gtk-vnc2' \
		--rpm-tag 'Recommends: openssh-clients' \
		--rpm-tag 'Suggests: freerdp' \
		--rpm-tag 'Suggests: xdg-utils' \
		--rpm-tag 'Suggests: fuse-sshfs' \
		--rpm-tag 'Suggests: nautilus' \
		--rpm-tag 'Suggests: gvfs' \
		usr
	@echo "\033[92mOK: $(PKG_RPM)\033[0m"

clean:
	rm -rf $(TMPINSTALLDIR)
	rm -f $(PKG_DEB) $(PKG_RPM)
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name '*.pyc' -delete 2>/dev/null || true
