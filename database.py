"""
Database module for MongoDB operations
"""
from motor.motor_asyncio import AsyncIOMotorClient
from config import Config
import logging
import re
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

class Database:
    """MongoDB database handler"""
    
    def __init__(self):
        self.client = None
        self.db = None
        
    async def connect(self):
        """Connect to MongoDB"""
        try:
            self.client = AsyncIOMotorClient(Config.MONGODB_URI, serverSelectionTimeoutMS=5000)
            self.db = self.client[Config.DATABASE_NAME]
            # Test connection
            await self.client.admin.command('ping')
            await self.db.users.create_index('user_id', unique=True)
            await self.db.groups.create_index('chat_id', unique=True)
            await self.db.shares.create_index('expires_at', expireAfterSeconds=0)
            await self.db.tickets.create_index('expires_at', expireAfterSeconds=0)
            await self.db.library.create_index([('scope', 1), ('scope_id', 1), ('file_unique_id', 1)], unique=True)
            await self.db.rules.create_index([('chat_id', 1), ('keyword', 1)], unique=True)
            logger.info("Connected to MongoDB successfully")
        except Exception as e:
            logger.error(f"Failed to connect to MongoDB: {e}")
            if self.client is not None:
                self.client.close()
            raise
            
    async def close(self):
        """Close MongoDB connection"""
        if self.client:
            self.client.close()
            logger.info("MongoDB connection closed")
    
    # User operations
    async def add_user(self, user_id, username=None, first_name=None):
        """Add or update user in database"""
        user_data = {
            "user_id": user_id,
            "username": username,
            "first_name": first_name
        }
        await self.db.users.update_one(
            {"user_id": user_id},
            {"$set": user_data},
            upsert=True
        )
    
    async def get_user(self, user_id):
        """Get user from database"""
        return await self.db.users.find_one({"user_id": user_id})
    
    async def get_all_users(self):
        """Get all users from database"""
        cursor = self.db.users.find({})
        return await cursor.to_list(length=None)
    
    async def get_users_count(self):
        """Get total users count"""
        return await self.db.users.count_documents({})

    async def iter_users(self):
        """Stream users without loading the entire collection into memory."""
        async for user in self.db.users.find({'broadcast_opt_out': {'$ne': True}}, {'user_id': 1}):
            yield user

    async def set_broadcast_opt_out(self, user_id, opt_out):
        await self.db.users.update_one({'user_id': user_id}, {'$set': {'broadcast_opt_out': opt_out}}, upsert=True)

    async def save_output_caption(self, user_id, template):
        await self.db.users.update_one({'user_id': user_id}, {'$set': {'preferences.output_caption': template}}, upsert=True)

    async def save_preferences(self, user_id, preferences):
        await self.db.users.update_one(
            {'user_id': user_id}, {'$set': {'preferences': preferences}}, upsert=True)

    async def record_job(self, user_id, action, processed_bytes):
        await self.db.users.update_one(
            {'user_id': user_id},
            {'$inc': {'jobs_completed': 1, 'storage_used': processed_bytes},
             '$push': {'recent_jobs': {'$each': [{'action': action,
                 'completed_at': datetime.now(timezone.utc)}], '$slice': -10}}}, upsert=True)
    
    # Thumbnail operations
    async def save_thumbnail(self, user_id, file_id):
        """Save user's permanent thumbnail"""
        await self.db.users.update_one(
            {"user_id": user_id},
            {"$set": {"thumbnail": file_id}},
            upsert=True
        )
    
    async def get_thumbnail(self, user_id):
        """Get user's permanent thumbnail"""
        user = await self.get_user(user_id)
        return user.get("thumbnail") if user else None
    
    async def delete_thumbnail(self, user_id):
        """Delete user's permanent thumbnail"""
        await self.db.users.update_one(
            {"user_id": user_id},
            {"$unset": {"thumbnail": ""}}
        )
    
    # Storage tracking
    async def update_storage(self, user_id, file_size):
        """Update user's storage usage"""
        await self.db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"storage_used": file_size}},
            upsert=True
        )
    
    async def get_storage(self, user_id):
        """Get user's storage usage"""
        user = await self.get_user(user_id)
        return user.get("storage_used", 0) if user else 0

    async def create_share(self, share):
        await self.db.shares.insert_one(share)

    async def get_share(self, token_hash):
        return await self.db.shares.find_one({'_id': token_hash, 'expires_at': {'$gt': datetime.now(timezone.utc)}})

    async def revoke_share(self, token_hash, owner_id):
        result = await self.db.shares.delete_one({'_id': token_hash, 'owner_id': owner_id})
        return result.deleted_count > 0

    async def save_library(self, item):
        return await self.db.library.find_one_and_update(
            {'scope': item['scope'], 'scope_id': item['scope_id'], 'file_unique_id': item['file_unique_id']},
            {'$set': {key: value for key, value in item.items() if key != '_id'}, '$setOnInsert': {'_id': item['_id']}},
            upsert=True, return_document=True)

    async def get_library(self, item_id):
        return await self.db.library.find_one({'_id': item_id})

    async def delete_library(self, item_id, scope, scope_id):
        result = await self.db.library.delete_one({'_id': item_id, 'scope': scope, 'scope_id': scope_id})
        return bool(result.deleted_count)

    @staticmethod
    def library_query(text, user_id=None, group_id=None, public_only=False):
        scopes = [{'scope': 'public'}]
        if not public_only:
            scopes.append({'scope': 'group', 'scope_id': group_id} if group_id is not None
                          else {'scope': 'personal', 'scope_id': user_id})
        query = {'$or': scopes}
        terms = text.strip().split()[:8]
        if terms:
            query['$and'] = [{'search_text': {'$regex': re.escape(term), '$options': 'i'}} for term in terms]
        return query

    async def search_library(self, text, user_id=None, group_id=None, offset=0, public_only=False):
        query = self.library_query(text, user_id, group_id, public_only)
        cursor = self.db.library.find(query).sort('_id', -1).skip(offset).limit(Config.SEARCH_PAGE_SIZE + 1)
        return await cursor.to_list(length=Config.SEARCH_PAGE_SIZE + 1)

    async def get_group(self, chat_id):
        return await self.db.groups.find_one({'chat_id': chat_id}) or {'chat_id': chat_id}

    async def set_group(self, chat_id, key, value):
        await self.db.groups.update_one({'chat_id': chat_id}, {'$set': {key: value}}, upsert=True)

    async def set_rule(self, chat_id, keyword, response):
        await self.db.rules.update_one({'chat_id': chat_id, 'keyword': keyword},
                                      {'$set': {'response': response}}, upsert=True)

    async def get_rule(self, chat_id, keyword):
        return await self.db.rules.find_one({'chat_id': chat_id, 'keyword': keyword})

    async def delete_rule(self, chat_id, keyword):
        result = await self.db.rules.delete_one({'chat_id': chat_id, 'keyword': keyword})
        return bool(result.deleted_count)

    async def list_rules(self, chat_id):
        return await self.db.rules.find({'chat_id': chat_id}).limit(50).to_list(length=50)

    async def issue_ticket(self, ticket):
        await self.db.tickets.insert_one(ticket)

    async def get_ticket(self, digest, kind):
        return await self.db.tickets.find_one({'_id': digest, 'kind': kind,
                                            'expires_at': {'$gt': datetime.now(timezone.utc)}})

    async def consume_ticket(self, digest, kind):
        return await self.db.tickets.find_one_and_delete({'_id': digest, 'kind': kind,
                                                        'expires_at': {'$gt': datetime.now(timezone.utc)}})

    async def revoke_link(self, token_hash, user_id):
        result = await self.db.tickets.delete_one(
            {'_id': token_hash, 'user_id': user_id, 'kind': {'$in': ['web_file', 'short_url']}})
        return bool(result.deleted_count)

    async def save_cloud(self, user_id, provider, encrypted_credentials):
        await self.db.users.update_one({'user_id': user_id},
            {'$set': {f'cloud_accounts.{provider}': encrypted_credentials}}, upsert=True)

    async def delete_cloud(self, user_id, provider):
        await self.db.users.update_one({'user_id': user_id}, {'$unset': {f'cloud_accounts.{provider}': ''}})

    async def refresh_cloud(self, user_id, provider, previous, refreshed):
        """Compare-and-swap avoids overwriting a newer connection or undoing a disconnect."""
        await self.db.users.update_one({'user_id': user_id, f'cloud_accounts.{provider}': previous},
                                      {'$set': {f'cloud_accounts.{provider}': refreshed}})

# Global database instance
db = Database()
