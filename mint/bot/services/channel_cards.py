"""Result cards for the channel/bot: «Trade History», «Statistics», trade table.

Drawn locally with Pillow (no headless browser on Railway) in the platform's dark/mint
look. Geometry, colours and type sizes are measured off the binodex.app screenshots the
owner supplied (``reference-images``: Trade History, Statistics, the trades table) scaled to
393 pt wide and 3 px/pt (1179 px, a phone screenshot). Everything is supersampled 2x and
downscaled, so circles, curves and text edges are antialiased.

Type: the platform uses Gilroy, a commercial font that is not bundled. If licensed
``Gilroy-{Regular,Medium,SemiBold,Bold}.ttf`` files are put into ``assets/fonts`` they are
used as is; otherwise Outfit (OFL, the closest free match for Gilroy's figures and Latin)
is used, and Onest (OFL) for Cyrillic text, which Outfit lacks.

Figures come from the supplied ``result_model.Summary`` and its trades. The account layout
marks a demo account and the sample layout adds its preview header. The editorial layout
shows trade cards or period statistics without account selectors or modal controls.