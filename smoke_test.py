import os
import tempfile
from fastapi.testclient import TestClient


def main():
    # Test only a temporary local database, never production.
    for name in ('VERCEL','DATABASE_URL','POSTGRES_URL','DATABASE_URL_POOLED','POSTGRES_PRISMA_URL','PRISMA_DATABASE_URL','POSTGRES_URL_NON_POOLING'):
        os.environ.pop(name, None)
    with tempfile.TemporaryDirectory() as directory:
        os.environ['SQLITE_PATH'] = directory + '/test.db'
        from api.index import app
        from db import FeedDatabase
        with TestClient(app) as client:
            assert client.get('/').headers['content-type'].startswith('text/html')
            assert client.get('/health').json()['database'] == 'sqlite'
            ids, cursor = [], None
            while True:
                params = {'limit': 5}
                if cursor:
                    params['cursor'] = cursor
                response = client.get('/feed', params=params)
                assert response.status_code == 200, response.text
                data = response.json()
                ids.extend(i['video']['video_id'] for i in data['items'])
                cursor = data['next_cursor']
                if not cursor:
                    break
            assert len(ids) == len(set(ids)) == 50
            response = client.post('/feed/merge', json={'video_ids':['vid_001','vid_002']})
            assert response.status_code == 200, response.text
            data = response.json()
            assert [c['video_id'] for c in data['clips']] == ['vid_001','vid_002']
            db = FeedDatabase(os.environ['SQLITE_PATH'])
            assert db.get_video(data['merged_video']['video_id'])
            assert db.get_playlist(data['playlist']['playlist_id'])
            assert data['playlist']['playlist_id'] in db.get_master_playlist_for_user('user_001').playlist_ids
            db.seed_if_empty(50)
            assert len(db.list_all_videos()) == 51
            assert client.post('/feed/merge',json={'video_ids':['vid_001','vid_001']}).status_code == 400
            assert client.get('/feed?cursor=bad').status_code == 400
            assert client.get('/feed?user_id=unknown').status_code == 404
            assert client.get('/feed?limit=0').status_code == 422
            print('PASS: HTML, health, 50 unique feed items, merge sequence, persisted video/playlist/master, reseeding, invalid requests')

if __name__ == '__main__':
    main()
