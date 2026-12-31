# make            compile the translations (they are also in the repository)
# make install    PREFIX=/usr/local, DESTDIR=
# make check      the tests that need no phone and no screen
# make smoke      the whole program with a pretended phone (needs a screen, or xvfb-run)
PYTHON ?= python3
PREFIX ?= /usr/local
OWNER ?=
VERSION := $(shell sed -n 's/^VERSION = "\(.*\)"/\1/p' phonetabs/__init__.py)
APP_ID := $(basename $(notdir $(wildcard packaging/io.github.*.PhoneTabs.desktop)))
LIB = $(DESTDIR)$(PREFIX)/share/phonetabs
MO = $(patsubst po/%.po,phonetabs/locale/%/LC_MESSAGES/phonetabs.mo,$(wildcard po/*.po))

all: $(MO)

phonetabs/locale/%/LC_MESSAGES/phonetabs.mo: po/%.po
	mkdir -p $(@D)
	msgfmt --check -o $@ $<

po/phonetabs.pot: $(wildcard phonetabs/*.py)
	xgettext --from-code=UTF-8 --language=Python --keyword=_ --add-location=file --sort-by-file \
	  --package-name=PhoneTabs --copyright-holder="The PhoneTabs contributors" -o $@ $(sort $^)
	sed -i '/^"POT-Creation-Date/d' $@

translations: po/phonetabs.pot
	for po in po/*.po; do msgmerge --quiet --update --backup=none --no-fuzzy-matching $$po $<; done
	$(MAKE) all

helper:
	helper/build.sh

check: all
	$(PYTHON) -W error::ResourceWarning -m unittest discover -s tests -p 'test_*.py'
	desktop-file-validate packaging/$(APP_ID).desktop
	appstreamcli validate --no-net packaging/$(APP_ID).metainfo.xml

smoke: all
	$(PYTHON) tests/smoke.py

install: all
	mkdir -p $(LIB)
	cp -r phonetabs $(LIB)/
	find $(LIB) -name __pycache__ -type d -prune -exec rm -r {} +
	mkdir -p $(DESTDIR)$(PREFIX)/bin
	sed 's|@LIB@|$(PREFIX)/share/phonetabs|' packaging/phonetabs.in > $(DESTDIR)$(PREFIX)/bin/phonetabs
	chmod 755 $(DESTDIR)$(PREFIX)/bin/phonetabs
	mkdir -p $(DESTDIR)$(PREFIX)/share/applications
	sed 's|^Exec=|Exec=$(PREFIX)/bin/|' packaging/$(APP_ID).desktop > $(DESTDIR)$(PREFIX)/share/applications/$(APP_ID).desktop
	install -Dm644 packaging/$(APP_ID).metainfo.xml $(DESTDIR)$(PREFIX)/share/metainfo/$(APP_ID).metainfo.xml
	install -Dm644 phonetabs/data/icons/hicolor/scalable/apps/$(APP_ID).svg \
	  $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/$(APP_ID).svg

uninstall:
	rm -rf $(LIB)
	rm -f $(DESTDIR)$(PREFIX)/bin/phonetabs $(DESTDIR)$(PREFIX)/share/applications/$(APP_ID).desktop \
	  $(DESTDIR)$(PREFIX)/share/metainfo/$(APP_ID).metainfo.xml \
	  $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/$(APP_ID).svg

owner:
	$(PYTHON) packaging/set_owner.py $(OWNER)

.PHONY: all translations helper check smoke install uninstall owner
