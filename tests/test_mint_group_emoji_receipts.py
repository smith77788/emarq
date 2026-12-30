"""Actual Bot API chat type, not sign of the destination ID, identifies a receipt."""
from unittest.mock import AsyncMock
from types import SimpleNamespace

import pytest
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from test_mint_oauth_admit import oauth  # noqa: F401


@pytest.mark.parametrize(('chat_id','kind'), [(-42,'group'),(-10042,'supergroup'),(-10043,'channel'),(42,'private')])
@pytest.mark.asyncio
async def test_editor_receipt_uses_actual_chat_type(request, monkeypatch, caplog, chat_id, kind):
    mint = request.getfixturevalue('oauth')
    from bot.editor import service, campaign_posts
    from bot import premium_emoji as pe
    monkeypatch.setattr(mint.settings,'channel_premium_emoji',True)
    icon='12345678942'
    monkeypatch.setattr(pe,'_pack',{'✅':(icon,)})
    monkeypatch.setattr(pe,'refresh_brand_pack',AsyncMock(return_value=True))
    campaign = campaign_posts.Campaign('fixture','ru','Fixture','','','✅ Готово','',None)
    markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Проверка',url='https://example.invalid',icon_custom_emoji_id=icon)]])
    receipt=Message.model_validate({'message_id':42,'date':1,'chat':{'id':chat_id,'type':kind},'caption':'✅ Готово','caption_entities':[{'type':'custom_emoji','offset':0,'length':1,'custom_emoji_id':icon}],'reply_markup':markup.model_dump()})
    bot=SimpleNamespace(send_photo=AsyncMock(return_value=receipt))
    with caplog.at_level('INFO'):
        assert await service.send_campaign(bot,chat_id,4242,campaign,[b'synthetic'],reply_markup=markup) is receipt
    bot.send_photo.assert_awaited_once()
    assert f'{kind} post 4242 caption requested=1 retained=1' in caplog.text
    assert f'{kind} post 4242 buttons requested=1 retained=1' in caplog.text
    assert str(chat_id) not in '\n'.join(r.getMessage() for r in caplog.records if 'Editorial brand receipt:' in r.getMessage()).replace('4242','')
