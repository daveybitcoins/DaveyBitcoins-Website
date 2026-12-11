# DaveyBitcoins-Website

The EMA Scanner still refreshes its stock signals from completed New York sessions. Its workflow retains the stock input before optional index context and can replay that input if publishing fails. Outside the capture window, the workflow can refresh BTC without advancing the equity date.

Market breadth is retired. Its old history and scripts remain available in Git history.

The scanner can recover a missed close after midnight. It uses the date of each
TradingView regular-session daily bar, not the date of the request. It can read a
dated previous bar when the feed has already started the next overnight session,
rebuilding the 8/13/21-week EMA from the prior week's EMA and the verified
regular close. Unverifiable rows in the selected Top 300 block publication.
