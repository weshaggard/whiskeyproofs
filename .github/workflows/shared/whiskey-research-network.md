---
# Network allowlist shared by the agentic whiskey-index workflows
# (find-new-releases.md and fix-broken-urls.md). The agent runs behind the gh-aw
# (AWF) firewall and can reach only these domains; each entry also allows its
# subdomains. Deterministic workflow steps (validators, the publication gate)
# run outside the firewall and are not limited by this list.
#
# To allow another site (for example a new distillery's official site):
#   1. Add its registrable domain below, in the matching group.
#   2. Run `gh aw compile` and commit this file together with the regenerated
#      .lock.yml files.
# Blocked requests are listed in the run's firewall logs
# (`gh aw logs find-new-releases` or `gh aw audit <run-url>`).
network:
  allowed:
    - defaults
    - github
    - python
    # Discovery sources from .github/prompts/find-new-releases.prompt.md and
    # fallback references from .github/prompts/fix-broken-urls.prompt.md
    - breakingbourbon.com
    - bourbonculture.com
    - thewhiskeywash.com
    - fredminnick.com
    - whiskyadvocate.com
    # TTB COLA public registry
    - ttbonline.gov
    # Press-release wires and trade/reference sites already cited in the index
    - prnewswire.com
    - businesswire.com
    - globenewswire.com
    - bevnet.com
    - thedailypour.com
    - distiller.com
    - drinkhacker.com
    - bourbonobsessed.com
    - thebourbondeluxe.com
    - kybourbon.com
    - kentuckybourbonwhiskey.com
    # Official distillery and brand sites (domains cited at least three times in
    # _data/whiskeyindex.csv when this list was generated)
    - 13thcolonydistillery.com
    - 15stars.com
    - 1792bourbon.com
    - 2xowhiskey.com
    - angelsenvy.com
    - asmithbowman.com
    - augustakydistillery.com
    - baltimorespiritsco.com
    - bardstownbourbon.com
    - barrellbourbon.com
    - basilhaydenbourbon.com
    - beamdistilling.com
    - bibandtuckerbourbon.com
    - bluebirddistilling.com
    - bluenotebourbon.com
    - bradshawbourbon.com
    - breckenridgedistillery.com
    - brothersbondbourbon.com
    - brushcreekdistillery.com
    - buffalotracedistillery.com
    - bulleit.com
    - buzzardsroostwhiskey.com
    - calumetbourbon.com
    - caseyjonesdistillery.com
    - castleandkey.com
    - catheaddistillery.com
    - cedarridgedistillery.com
    - chattanoogawhiskey.com
    - chickencockwhiskey.com
    - copperandcaskspirits.com
    - darkartswhiskey.com
    - debonairgentlemen.com
    - distilleryofmodernart.com
    - docbrownfarm.com
    - drinkmhs.com
    - elijahcraig.com
    - fathertime-bourbon.com
    - fiddlerwhiskey.com
    - fiercenkind.com
    - fincasawhiskey.com
    - fourbranches.com
    - fourrosesbourbon.com
    - freyranch.com
    - garrisonbros.com
    - gentlemanscutbourbon.com
    - ghostwoodwhiskey.com
    - greenbrierdistillery.com
    - greenriverwhiskey.com
    - hardtruth.com
    - heavenhill.com
    - heavenhilldistillery.com
    - holladaybourbon.com
    - horsesoldierbourbon.com
    - ironrootrepublic.com
    - jackdaniels.com
    - jamesepepper.com
    - jeffersonsbourbon.com
    - jepthacreed.com
    - josephmagnus.com
    - journeyman.com
    - kentuckypeerless.com
    - kingofkentucky.com
    - kingscountydistillery.com
    - knobcreek.com
    - kooperswhiskey.com
    - kysenatorbourbon.com
    - larrikinbourbon.com
    - lassomotelwhiskey.com
    - lawswhiskeyhouse.com
    - limestonebranch.com
    - lockeandcodistilling.com
    - lostlanternwhiskey.com
    - luxrowdistillers.com
    - makersmark.com
    - michters.com
    - milamandgreenewhiskey.com
    - nashvillebarrelco.com
    - neeleyfamilydistillery.com
    - newriffdistilling.com
    - oakloredistilling.com
    - oldcarterwhiskeyco.com
    - oldelk.com
    - oldforester.com
    - penelopebourbon.com
    - pinhookbourbon.com
    - preservationdistillery.com
    - proofandwood.com
    - proofdistillers.com
    - pursuitspirits.com
    - rabbitholedistillery.com
    - rarecharacterwhiskey.com
    - rebelbourbon.com
    - redemptionwhiskey.com
    - redwoodempirewhiskey.com
    - remusbourbon.com
    - rocktowndistillery.com
    - russellsreserve.com
    - sagamorespirit.com
    - seelbachs.com
    - shortbarrelbourbon.com
    - silkvelvetwhiskey.com
    - silverbellywhiskey.com
    - silverthornreserve.com
    - southerndistillingcompany.com
    - southerngracedistilleries.com
    - starlightdistillery.com
    - stillaustin.com
    - stitzelwellerdistillery.com
    - suntoryglobalspirits.com
    - sweetenscovespirits.com
    - templetonamericanwhiskey.com
    - tendaybourbon.com
    - thefrankaugust.com
    - theoldrickhouse.com
    - villagegarage.com
    - wheelhorsewhiskey.com
    - whiskeyacres.com
    - whistlepigwhiskey.com
    - widowjane.com
    - wiglewhiskey.com
    - wildernesstraildistillery.com
    - wildturkeybourbon.com
    - woodfordreserve.com
    - woodinvillewhiskeyco.com
    - woodsonwhiskey.com
    - woodycreekdistillers.com
    - wyomingwhiskey.com
    - yellowstonebourbon.com
---